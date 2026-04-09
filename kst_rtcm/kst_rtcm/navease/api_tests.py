#!/usr/bin/env python3
"""
Navease API 用例：自行查看响应码与数据是否符合预期。

data 字段来源：来自服务端 KSR-0xA00 响应体。响应 = 18 字节头 + payload；
payload 长度由头中 url_len 指定。解析时把该段字节按 UTF-8 解码得到 data：
成功时为完整下载 URL，失败时为错误文案（如 [AUTH_FAILED]...）。由 new_test.parse_ksr_a00_response 解析。

跑完测试后，若 TC-001 成功得到下载 URL，则：
  - Range 方式下载到 navease/range_dl/ 并解析为 .eph/.rtcm3
  - 正常方式下载到 navease/dl/ 并解析为 .eph/.rtcm3

TC-001 正常鉴权获取下载链接
TC-002 无效 cred 鉴权
TC-003 数据类型参数校验（data 仅支持 eph/epo，用非法值）
TC-004 卫星系统参数校验（gnss 非法值）
TC-005 配额耗尽测试（仅测有限额度 key：testappkey010，5 设备/10 次 EPH）→ python api_tests.py 005
TC-006 多位置测试（国内 2 个 + 国外多个 + 极端点）
TC-007 组合 GNSS 系统测试（gps,bds / gps+bds 等多种组合格式）
TC-010 过期 ticket 下载验证（获取链接 → 等待 TTL 过期 → 验证旧链接失败 → 重新请求验证恢复）

组合测试（北京+纽约）：python api_tests.py combo
  北京、纽约 各请求一次组合系统（gnss=gps,bds,galileo,qzss），API 每位置返回一个组合数据包；下载 → 解析 → 与标准 RINEX 对比分析，报告写入 dl/compare_result_combined.txt

==============================================================================
报警邮件功能（条件触发模式）
==============================================================================
新的报警机制：只在检测到异常时才发送邮件，正常情况下只记录日志。

报警触发条件：
  - EPH: GPS/BDS/Galileo 任一系统卫星数 < 阈值（默认 12 颗）
  - EPO: GPS/BDS/Galileo 任一系统卫星数 < 阈值（默认 20 颗）

报警邮件包含：
  - 异常项汇总表（区域、系统、实际颗数、阈值、差额）
  - 完整测试数据的 CSV 附件

报警冷却时间：30 分钟（可配置，防止频繁报警）

查看报警阈值配置：
  python api_tests.py --show-thresholds

==============================================================================
定时任务功能
==============================================================================
新增定时执行测试和发送邮件的功能（不影响现有手动测试）：

  # 查看 cron 表达式解析结果
  python api_tests.py --show-cron "0 9 * * *"

  # 定时执行测试（每天9点运行 region-eph + region-epo）
  python api_tests.py --cron "0 9 * * *"

  # 立即执行一次定时测试（用于验证配置）
  python api_tests.py --cron "0 9 * * *" --cron-once

  # 自定义 cron 表达式
  python api_tests.py --cron "0 9,18 * * *"     # 每天9点和18点
  python api_tests.py --cron "0 */6 * * *"       # 每6小时
  python api_tests.py --cron "0 9 * * 1-5"       # 工作日9点

常用 cron 表达式：
  分 时 日 月 周
  * * * * * - 每分钟
  0 9 * * * - 每天9:00
  0 */6 * * * - 每6小时
  0 9,18 * * * - 每天9:00和18:00
  0 9 * * 1-5 - 工作日9:00
  0 9 * * 1,3,5 - 每周一三五9:00

==============================================================================
邮件配置说明
==============================================================================
邮件配置分为两套，互不影响：

1. 手动测试邮件（EMAIL_CONFIG）：
   - 收件人: 728165860@qq.com（单人）
   - 主题前缀: [Navease测试报告]
   - 触发: python api_tests.py region-eph / region-epo

2. 定时任务邮件（SCHEDULED_EMAIL_CONFIG）：
   - 收件人: 多个（可配置）
   - 主题前缀: [Navease定时测试报告]
   - 触发: python api_tests.py --cron "..."

配置位置: api_tests.py 第 186 行（EMAIL_CONFIG）和第 200 行（SCHEDULED_EMAIL_CONFIG）

==============================================================================
Windows 定时任务设置（使用 Task Scheduler）
==============================================================================
1. 打开 "任务计划程序"
2. 创建基本任务 → 设置触发器（按需选择）→ 操作选择 "启动程序"
3. 程序/脚本: python
4. 参数: api_tests.py --cron "0 9 * * *" --cron-once
5. 起始位置: navease目录路径

或者使用 setup_scheduled_task.py 脚本:
  python setup_scheduled_task.py              # 交互式创建
  python setup_scheduled_task.py --create     # 使用默认配置创建
  python setup_scheduled_task.py --show       # 显示配置
  python setup_scheduled_task.py --delete     # 删除任务
"""

import os
import sys
import time
import struct
import hmac
import hashlib
import base64
import argparse
import requests
from datetime import datetime, timedelta
from new_test import (
    API_BASE_URL,
    parse_ksr_a00_response,
    KSRTCM_HEADER_LEN,
    print_request_params,
)

# ========== 定时任务模块 ==========
CRON_CONFIG = {
    "default_cron": "0 9 * * *",  # 每天早上9点
    "default_timezone": "Asia/Shanghai",
}

_scheduler_running = False


def parse_cron_expression(cron_expr: str) -> dict:
    """解析 cron 表达式，返回配置和下次执行时间"""
    parts = cron_expr.strip().split()
    if len(parts) != 5:
        raise ValueError(f"Cron 表达式需要5段(分 时 日 月 周)，当前: {cron_expr}")
    
    minute, hour, day, month, weekday = parts
    
    def parse_field(field: str, min_val: int, max_val: int) -> list:
        if field == "*":
            return list(range(min_val, max_val + 1))
        values = set()
        for part in field.split(","):
            if "-" in part:
                start, end = part.split("-")
                values.update(range(int(start), int(end) + 1))
            elif "/" in part:
                base, step = part.split("/")
                base = int(base) if base != "*" else min_val
                values.update(range(base, max_val + 1, int(step)))
            else:
                values.add(int(part))
        return sorted(values)
    
    result = {
        "minute": parse_field(minute, 0, 59),
        "hour": parse_field(hour, 0, 23),
        "day": parse_field(day, 1, 31),
        "month": parse_field(month, 1, 12),
        "weekday": parse_field(weekday, 0, 6),
        "raw": cron_expr
    }
    result["next_run"] = _get_next_run_time(result)
    return result


def _get_next_run_time(cron_parts: dict) -> datetime:
    """计算下次执行时间"""
    now = datetime.now()
    for day_offset in range(367):
        check_date = now + timedelta(days=day_offset)
        if check_date.month not in cron_parts["month"]:
            continue
        if check_date.day not in cron_parts["day"]:
            continue
        if check_date.isoweekday() % 7 not in cron_parts["weekday"]:
            continue
        for hour in cron_parts["hour"]:
            for minute in cron_parts["minute"]:
                candidate = check_date.replace(hour=hour, minute=minute, second=0, microsecond=0)
                if candidate > now:
                    return candidate
    return now + timedelta(weeks=1)


def get_next_run_display(cron_parts: dict) -> str:
    """获取下次执行的友好显示"""
    next_run = cron_parts["next_run"]
    delta = next_run - datetime.now()
    if delta.days > 0:
        return f"{next_run.strftime('%Y-%m-%d %H:%M')} (约{delta.days}天{delta.seconds//3600}小时后)"
    elif delta.seconds >= 3600:
        return f"{next_run.strftime('%Y-%m-%d %H:%M')} (约{delta.seconds//3600}小时{(delta.seconds%3600)//60}分钟后)"
    else:
        return f"{next_run.strftime('%Y-%m-%d %H:%M')} (约{delta.seconds//60}分钟后)"


# 本脚本所在目录（navease），用于导入同目录模块及生成 range_dl/dl 路径
_NAVEASE_DIR = os.path.dirname(os.path.abspath(__file__))
if _NAVEASE_DIR not in sys.path:
    sys.path.insert(0, _NAVEASE_DIR)

# 项目根上一级，用于 rtcm_checker（内部 import kst_rtcm）
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

# 下载与解析输出目录（与需求路径一致）
RANGE_DL_DIR = os.path.join(_NAVEASE_DIR, "range_dl")
DL_DIR = os.path.join(_NAVEASE_DIR, "dl")

# =============================================================================
# 最新鉴权：AK+SDK（auth_method=0x03），与 test_beijing_gnss2.py 保持一致（不依赖数据库）
# =============================================================================
APP_KEY = "uqwfdkL65O9w1CHNpf5K09qAmGP8GsAK"
APP_SECRET_RAW = "KytHPzUKZs6YXeFEDGT4tCNWVUFxMkAA"  # 32 位 ASCII 明文，直接 encode('ascii') 作 HMAC key，不做 base64 解码
AUTH_KEY_HEX = "01234567890123456789012345678901"  # 32 字节 authkey，按 ASCII 字节使用

# =============================================================================
# 邮件发送配置（用于发送测试报告）
# =============================================================================
# 手动测试邮件配置（仅发给个人）
EMAIL_CONFIG = {
    "enabled": True,  # 设为 True 启用邮件发送
    "smtp_server": "smtp.feishu.cn",  # SMTP 服务器（飞书邮箱）
    "smtp_port": 465,  # SMTP 端口（飞书使用 465 或 994）
    "use_ssl": True,  # 飞书使用 SSL
    "use_tls": False,  # 465端口不需要starttls
    "sender_email": "kangmingsi@kisilicon.com",  # 发件人邮箱（飞书邮箱）
    "sender_password": "zMMCMoo3IhJJsaDI",  # 飞书邮箱授权码（非登录密码）
    "receiver_email": "728165860@qq.com",  # 收件人邮箱（QQ邮箱）- 仅个人
    "subject_prefix": "[Navease测试报告]",  # 邮件主题前缀
}

# 定时任务邮件配置（可发给多人）
SCHEDULED_EMAIL_CONFIG = {
    "enabled": True,  # 设为 True 启用邮件发送
    "smtp_server": "smtp.feishu.cn",
    "smtp_port": 465,
    "use_ssl": True,
    "use_tls": False,
    "sender_email": "kangmingsi@kisilicon.com",
    "sender_password": "zMMCMoo3IhJJsaDI",
    "receiver_emails": [  # 多个收件人
        "dongjinxing@kisilicon.com","liuqun@kisilicon.com",
        # 添加更多收件人，例如：
        # "colleague1@example.com",
        # "colleague2@example.com",
    ],
    "subject_prefix": "[Navease定时测试报告]",  # 定时任务邮件主题前缀
}

# =============================================================================
# 报警阈值配置（用于判断是否触发报警邮件）
# =============================================================================
ALERT_THRESHOLDS = {
    "eph": {
        "gps": 12,      # GPS < 12 颗则报警
        "bds": 12,      # BDS < 12 颗则报警
        "galileo": 12,  # Galileo < 12 颗则报警
    },
    "epo": {
        "gps": 20,      # GPS < 20 颗则报警
        "bds": 20,      # BDS < 20 颗则报警
        "galileo": 20,  # Galileo < 20 颗则报警
    },
    "alert_email": {
        "enabled": True,
        "subject_prefix": "[Navease报警]",  # 报警邮件主题前缀
        "cooldown_minutes": 30,  # 报警冷却时间（分钟），防止频繁报警
    }
}

# 上次报警时间记录（用于冷却）
_last_alert_time = None


def check_alerts(results, data_type):
    """
    检查测试结果，判断是否触发报警。

    Args:
        results: run_region_test 返回的结果列表
                 格式: [(区域名, 系统, 文件大小, 成功标志, 卫星颗数, 总历元数, 卫星详情, URL, 经度, 纬度), ...]
        data_type: "eph" 或 "epo"

    Returns:
        list: 报警项列表，每项为 (区域名, 系统, 实际颗数, 阈值, 差额)
              例如: [("中国_北京", "GPS", 8, 20, -12), ...]
    """
    if not results:
        return []

    thresholds = ALERT_THRESHOLDS.get(data_type, {})
    if not thresholds:
        return []

    alerts = []
    for result in results:
        name, sys_label, size, ok, num_sat, total_epo, sat_ids, sat_detail, url, lon, lat = result

        # 系统名称标准化（小写用于查找阈值）
        sys_key = sys_label.lower()

        # 获取阈值
        threshold = thresholds.get(sys_key, None)
        if threshold is None:
            continue  # 该系统没有配置阈值，跳过

        # 判断是否低于阈值
        if num_sat < threshold:
            diff = num_sat - threshold
            alerts.append({
                "region": name,
                "system": sys_label,
                "actual": num_sat,
                "threshold": threshold,
                "diff": diff,
                "longitude": lon,
                "latitude": lat,
            })

    return alerts


def generate_alert_email_body(eph_alerts, epo_alerts, timestamp):
    """
    生成报警邮件正文内容。

    Args:
        eph_alerts: EPH 报警项列表
        epo_alerts: EPO 报警项列表
        timestamp: 检测时间字符串

    Returns:
        str: HTML 格式的邮件正文
    """
    total_alerts = len(eph_alerts) + len(epo_alerts)
    severity = "严重" if total_alerts >= 5 else "一般" if total_alerts >= 2 else "轻微"

    body = f"""
    <html>
    <body>
    <h2>========== Navease 卫星数据异常报告 ==========</h2>

    <table style="border-collapse: collapse; margin: 10px 0;">
        <tr>
            <td style="padding: 5px; font-weight: bold;">检测时间:</td>
            <td style="padding: 5px;">{timestamp}</td>
        </tr>
        <tr>
            <td style="padding: 5px; font-weight: bold;">异常数量:</td>
            <td style="padding: 5px; color: red; font-weight: bold;">{total_alerts} 项</td>
        </tr>
        <tr>
            <td style="padding: 5px; font-weight: bold;">严重程度:</td>
            <td style="padding: 5px; color: {'red' if severity == '严重' else 'orange' if severity == '一般' else 'blue'}; font-weight: bold;">{severity}</td>
        </tr>
    </table>
    """

    # EPH 异常项
    if eph_alerts:
        body += """
    <h3 style="color: #333;">【EPH 异常项】</h3>
    <table border="1" style="border-collapse: collapse; margin: 10px 0;">
        <tr style="background-color: #f0f0f0;">
            <th style="padding: 8px;">区域</th>
            <th style="padding: 8px;">系统</th>
            <th style="padding: 8px;">实际颗数</th>
            <th style="padding: 8px;">阈值</th>
            <th style="padding: 8px;">差额</th>
            <th style="padding: 8px;">详情</th>
        </tr>
"""
        for alert in eph_alerts:
            body += f"""        <tr>
            <td style="padding: 8px;">{alert['region']}</td>
            <td style="padding: 8px;">{alert['system']}</td>
            <td style="padding: 8px; color: red; font-weight: bold;">{alert['actual']}</td>
            <td style="padding: 8px;">{alert['threshold']}</td>
            <td style="padding: 8px; color: red;">{alert['diff']}</td>
            <td style="padding: 8px;">← {'严重不足' if alert['diff'] <= -5 else '不足'}</td>
        </tr>
"""

        body += """    </table>
"""

    # EPO 异常项
    if epo_alerts:
        body += """
    <h3 style="color: #333;">【EPO 异常项】</h3>
    <table border="1" style="border-collapse: collapse; margin: 10px 0;">
        <tr style="background-color: #f0f0f0;">
            <th style="padding: 8px;">区域</th>
            <th style="padding: 8px;">系统</th>
            <th style="padding: 8px;">实际颗数</th>
            <th style="padding: 8px;">阈值</th>
            <th style="padding: 8px;">差额</th>
            <th style="padding: 8px;">详情</th>
        </tr>
"""
        for alert in epo_alerts:
            body += f"""        <tr>
            <td style="padding: 8px;">{alert['region']}</td>
            <td style="padding: 8px;">{alert['system']}</td>
            <td style="padding: 8px; color: red; font-weight: bold;">{alert['actual']}</td>
            <td style="padding: 8px;">{alert['threshold']}</td>
            <td style="padding: 8px; color: red;">{alert['diff']}</td>
            <td style="padding: 8px;">← {'严重不足' if alert['diff'] <= -5 else '不足'}</td>
        </tr>
"""

        body += """    </table>
"""

    body += """
    <p style="margin-top: 20px;">附件: 完整测试数据 CSV 文件（包含所有区域和系统的测试结果）</p>
    <p style="color: #666; font-size: 12px;">此邮件由 Navease 自动监控系统发送</p>
    </body>
    </html>
"""
    return body


def send_alert_email(eph_csv_path, epo_csv_path, eph_alerts, epo_alerts, timestamp):
    """
    发送报警邮件（包含异常汇总 + CSV 附件）。

    Args:
        eph_csv_path: EPH 测试结果 CSV 文件路径
        epo_csv_path: EPO 测试结果 CSV 文件路径
        eph_alerts: EPH 报警项列表
        epo_alerts: EPO 报警项列表
        timestamp: 检测时间字符串

    Returns:
        bool: 发送是否成功
    """
    import smtplib
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart
    from email.mime.base import MIMEBase
    from email.encoders import encode_base64
    from email.header import Header

    global _last_alert_time

    if not SCHEDULED_EMAIL_CONFIG.get("enabled"):
        print("[INFO] 邮件发送未启用，跳过报警邮件")
        return False

    # 检查冷却时间
    cooldown_minutes = ALERT_THRESHOLDS.get("alert_email", {}).get("cooldown_minutes", 30)
    if _last_alert_time:
        elapsed = (datetime.now() - _last_alert_time).total_seconds() / 60
        if elapsed < cooldown_minutes:
            print(f"[INFO] 报警冷却中（已发送过邮件，距今 {int(elapsed)} 分钟），跳过本次报警")
            return False

    receivers = SCHEDULED_EMAIL_CONFIG.get("receiver_emails", [])
    if not receivers:
        print("[WARNING] 未配置收件人，请检查 SCHEDULED_EMAIL_CONFIG")
        return False

    total_alerts = len(eph_alerts) + len(epo_alerts)
    subject_prefix = ALERT_THRESHOLDS.get("alert_email", {}).get("subject_prefix", "[Navease报警]")
    subject = f"{subject_prefix} EPO/EPH 卫星数异常 - {timestamp}"

    try:
        msg = MIMEMultipart()
        msg['From'] = Header(SCHEDULED_EMAIL_CONFIG["sender_email"])
        msg['To'] = Header(", ".join(receivers))
        msg['Subject'] = Header(subject, 'utf-8')

        # 添加 HTML 正文
        body = generate_alert_email_body(eph_alerts, epo_alerts, timestamp)
        msg.attach(MIMEText(body, 'html', 'utf-8'))

        # 添加 EPH CSV 附件
        if eph_csv_path and os.path.exists(eph_csv_path):
            with open(eph_csv_path, 'rb') as f:
                part = MIMEBase('application', 'octet-stream')
                part.set_payload(f.read())
                encode_base64(part)
                filename = os.path.basename(eph_csv_path)
                part.add_header('Content-Disposition', f'attachment; filename="{filename}"')
                msg.attach(part)

        # 添加 EPO CSV 附件
        if epo_csv_path and os.path.exists(epo_csv_path):
            with open(epo_csv_path, 'rb') as f:
                part = MIMEBase('application', 'octet-stream')
                part.set_payload(f.read())
                encode_base64(part)
                filename = os.path.basename(epo_csv_path)
                part.add_header('Content-Disposition', f'attachment; filename="{filename}"')
                msg.attach(part)

        # 发送邮件
        smtp_server = SCHEDULED_EMAIL_CONFIG["smtp_server"]
        smtp_port = SCHEDULED_EMAIL_CONFIG["smtp_port"]
        use_ssl = SCHEDULED_EMAIL_CONFIG.get("use_ssl", False)

        if use_ssl:
            server = smtplib.SMTP_SSL(smtp_server, smtp_port)
        else:
            server = smtplib.SMTP(smtp_server, smtp_port)
            if SCHEDULED_EMAIL_CONFIG.get("use_tls"):
                server.starttls()

        server.login(SCHEDULED_EMAIL_CONFIG["sender_email"], SCHEDULED_EMAIL_CONFIG["sender_password"])
        server.sendmail(
            SCHEDULED_EMAIL_CONFIG["sender_email"],
            receivers,
            msg.as_string()
        )
        server.quit()

        # 更新上次报警时间
        _last_alert_time = datetime.now()
        print(f"[INFO] 报警邮件已发送至: {', '.join(receivers)}")
        print(f"[INFO] EPH 异常: {len(eph_alerts)} 项, EPO 异常: {len(epo_alerts)} 项")
        return True

    except Exception as e:
        print(f"[ERROR] 报警邮件发送失败: {e}")
        return False


def run_scheduled_region_tests(cron_expr: str, run_once: bool = False):
    """
    执行定时区域测试（region-eph + region-epo），发送邮件报告。

    Args:
        cron_expr: cron 表达式（如 "0 9 * * *" 表示每天9点）
        run_once: True=立即执行一次后退出，False=进入定时循环
    """
    global _scheduler_running
    _scheduler_running = True

    print("\n" + "=" * 70)
    print("  Navease API 定时测试任务")
    print("=" * 70)
    print(f"  Cron 表达式: {cron_expr}")
    print(f"  模式: {'立即执行一次' if run_once else '定时循环'}")
    print("=" * 70)

    try:
        cron_parts = parse_cron_expression(cron_expr)
    except ValueError as e:
        print(f"\n[ERROR] Cron 表达式解析失败: {e}")
        return

    print(f"\n[INFO] Cron 解析成功!")
    print(f"[INFO] 分钟: {cron_parts['minute']}, 小时: {cron_parts['hour']}")
    print(f"[INFO] 日期: {cron_parts['day']}, 月份: {cron_parts['month']}, 星期: {cron_parts['weekday']}")

    examples = [
        ("0 9 * * *", "每天早上 9:00"),
        ("0 9 * * 1-5", "工作日早上 9:00"),
        ("0 */6 * * *", "每 6 小时"),
        ("0 */2 * * *", "每 2 小时"),
        ("30 9 * * *", "每天 9:30"),
        ("0 9,18 * * *", "每天 9:00 和 18:00"),
        ("0 9 * * 1,3,5", "每周一、三、五 9:00"),
    ]
    print("\n[INFO] 常用 cron 表达式:")
    for expr, desc in examples:
        marker = " ← 当前" if expr == cron_expr else ""
        print(f"    {expr:20} = {desc}{marker}")

    def execute_tests():
        """执行一次完整的区域测试，返回测试结果用于报警判断"""
        print("\n" + "-" * 70)
        print(f"  开始执行测试 | {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        print("-" * 70)

        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        results_summary = {}
        eph_csv_path = None
        epo_csv_path = None
        eph_results = []
        epo_results = []

        try:
            print("\n>>> 开始 EPH 区域测试...")
            # 暂时禁用定时邮件发送，手动获取 CSV 路径
            eph_results = run_region_test(data_type="eph", use_scheduled_email=False)
            eph_ok = sum(1 for r in eph_results if r[3]) if eph_results else 0
            eph_total = len(eph_results) if eph_results else 0
            results_summary["eph"] = {"success": eph_ok, "total": eph_total}

            # 获取 EPH CSV 路径
            import json
            config_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), "dl", "region_test", "test_config.json")
            if os.path.exists(config_file):
                with open(config_file, 'r', encoding='utf-8') as f:
                    config = json.load(f)
                    timestamp_eph = config.get("timestamp", timestamp)
                eph_csv_path = os.path.join(os.path.dirname(config_file), f"region_summary_eph.csv")

            print(f">>> EPH 完成: {eph_ok}/{eph_total} 成功")

            time.sleep(2)

            print("\n>>> 开始 EPO 区域测试...")
            epo_results = run_region_test(data_type="epo", use_scheduled_email=False)
            epo_ok = sum(1 for r in epo_results if r[3]) if epo_results else 0
            epo_total = len(epo_results) if epo_results else 0
            results_summary["epo"] = {"success": epo_ok, "total": epo_total}

            # 获取 EPO CSV 路径
            if os.path.exists(config_file):
                epo_csv_path = os.path.join(os.path.dirname(config_file), f"region_summary_epo.csv")

            print(f">>> EPO 完成: {epo_ok}/{epo_total} 成功")

        except Exception as e:
            print(f"\n[ERROR] 测试执行异常: {e}")
            import traceback
            traceback.print_exc()

        # 检查报警
        eph_alerts = check_alerts(eph_results, "eph")
        epo_alerts = check_alerts(epo_results, "epo")

        print("\n" + "=" * 70)
        print("  定时测试执行完成")
        print("=" * 70)
        print(f"  执行时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        print(f"  EPH: {results_summary.get('eph', {}).get('success', 0)}/{results_summary.get('eph', {}).get('total', 0)} 成功")
        print(f"  EPO: {results_summary.get('epo', {}).get('success', 0)}/{results_summary.get('epo', {}).get('total', 0)} 成功")
        print("=" * 70)

        # 判断是否需要发送报警邮件
        if eph_alerts or epo_alerts:
            print(f"\n[WARN] 检测到异常: EPH {len(eph_alerts)} 项, EPO {len(epo_alerts)} 项")
            send_alert_email(eph_csv_path, epo_csv_path, eph_alerts, epo_alerts, timestamp)
        else:
            print(f"\n[INFO] {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} 所有测试正常，无报警")

        return results_summary

    if run_once:
        print("\n[INFO] 立即执行测试...")
        execute_tests()
        return

    print(f"\n[INFO] 进入定时循环...")
    print(f"[INFO] 下次执行: {get_next_run_display(cron_parts)}")
    print("[INFO] 按 Ctrl+C 停止调度\n")

    while _scheduler_running:
        now = datetime.now()
        next_run = cron_parts["next_run"]

        if now >= next_run:
            print(f"\n\n{'!' * 70}")
            print(f"  执行时间: {now.strftime('%Y-%m-%d %H:%M:%S')}")
            print(f"{'!' * 70}\n")
            execute_tests()
            cron_parts["next_run"] = _get_next_run_time(cron_parts)
            print(f"\n[INFO] 下次执行: {get_next_run_display(cron_parts)}")

        seconds_to_next = (next_run - now).total_seconds()
        if seconds_to_next > 60:
            time.sleep(60)
        elif seconds_to_next > 10:
            time.sleep(10)
        else:
            time.sleep(1)


def stop_scheduler():
    """停止定时调度"""
    global _scheduler_running
    _scheduler_running = False
    print("\n[INFO] 调度器已停止...")


def send_test_report_email(csv_file_path, subject=None, data_type="eph"):
    """
    发送测试报告邮件（带CSV附件）

    Args:
        csv_file_path: CSV 报告文件路径
        subject: 邮件主题（可选）
        data_type: 数据类型 "eph" 或 "epo"
    """
    import smtplib
    import os
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart
    from email.mime.base import MIMEBase
    from email.encoders import encode_base64
    from email.header import Header
    from datetime import datetime

    if not EMAIL_CONFIG.get("enabled"):
        print("[INFO] 邮件发送未启用，报告仅保存到本地")
        return False

    if not subject:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        subject = f"{EMAIL_CONFIG['subject_prefix']} {data_type.upper()} 区域测试报告 - {timestamp}"

    try:
        msg = MIMEMultipart()
        msg['From'] = Header(EMAIL_CONFIG["sender_email"])
        msg['To'] = Header(EMAIL_CONFIG["receiver_email"])
        msg['Subject'] = Header(subject, 'utf-8')

        # 添加简单的邮件正文
        body = f"""
Navease API {data_type.upper()} 区域测试报告

测试完成，详见附件 CSV 报告。

发件时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
"""
        msg.attach(MIMEText(body, 'plain', 'utf-8'))

        # 添加 CSV 附件
        if os.path.exists(csv_file_path):
            with open(csv_file_path, 'rb') as f:
                part = MIMEBase('application', 'octet-stream')
                part.set_payload(f.read())
                encode_base64(part)
                filename = os.path.basename(csv_file_path)
                part.add_header('Content-Disposition', f'attachment; filename="{filename}"')
                msg.attach(part)
            print(f"[INFO] 已添加附件: {filename}")
        else:
            print(f"[WARNING] CSV 文件不存在: {csv_file_path}")
            return False

        # 连接 SMTP 服务器并发送
        smtp_server = EMAIL_CONFIG["smtp_server"]
        smtp_port = EMAIL_CONFIG["smtp_port"]
        use_ssl = EMAIL_CONFIG.get("use_ssl", False)

        if use_ssl:
            server = smtplib.SMTP_SSL(smtp_server, smtp_port)
        else:
            server = smtplib.SMTP(smtp_server, smtp_port)
            if EMAIL_CONFIG.get("use_tls"):
                server.starttls()

        server.login(EMAIL_CONFIG["sender_email"], EMAIL_CONFIG["sender_password"])
        server.sendmail(
            EMAIL_CONFIG["sender_email"],
            EMAIL_CONFIG["receiver_email"],
            msg.as_string()
        )
        server.quit()
        print(f"[INFO] 测试报告已发送到: {EMAIL_CONFIG['receiver_email']}")
        return True
    except Exception as e:
        print(f"[ERROR] 邮件发送失败: {e}")
        return False


def send_scheduled_report_email(csv_file_path, subject=None, data_type="eph"):
    """
    发送定时任务测试报告邮件（支持多个收件人）

    Args:
        csv_file_path: CSV 报告文件路径
        subject: 邮件主题（可选）
        data_type: 数据类型 "eph" 或 "epo"
    """
    import smtplib
    import os
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart
    from email.mime.base import MIMEBase
    from email.encoders import encode_base64
    from email.header import Header
    from datetime import datetime

    if not SCHEDULED_EMAIL_CONFIG.get("enabled"):
        print("[INFO] 定时任务邮件发送未启用，报告仅保存到本地")
        return False

    receivers = SCHEDULED_EMAIL_CONFIG.get("receiver_emails", [])
    if not receivers:
        print("[WARNING] 定时任务未配置收件人，请检查 SCHEDULED_EMAIL_CONFIG")
        return False

    if not subject:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        subject = f"{SCHEDULED_EMAIL_CONFIG['subject_prefix']} {data_type.upper()} 区域测试报告 - {timestamp}"

    try:
        msg = MIMEMultipart()
        msg['From'] = Header(SCHEDULED_EMAIL_CONFIG["sender_email"])
        msg['To'] = Header(", ".join(receivers))
        msg['Subject'] = Header(subject, 'utf-8')

        body = f"""Navease API {data_type.upper()} 区域定时测试报告

测试完成，详见附件 CSV 报告。

发件时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
发件类型: 定时任务自动发送
"""
        msg.attach(MIMEText(body, 'plain', 'utf-8'))

        if os.path.exists(csv_file_path):
            with open(csv_file_path, 'rb') as f:
                part = MIMEBase('application', 'octet-stream')
                part.set_payload(f.read())
                encode_base64(part)
                filename = os.path.basename(csv_file_path)
                part.add_header('Content-Disposition', f'attachment; filename="{filename}"')
                msg.attach(part)
            print(f"[INFO] 已添加附件: {filename}")
        else:
            print(f"[WARNING] CSV 文件不存在: {csv_file_path}")
            return False

        smtp_server = SCHEDULED_EMAIL_CONFIG["smtp_server"]
        smtp_port = SCHEDULED_EMAIL_CONFIG["smtp_port"]
        use_ssl = SCHEDULED_EMAIL_CONFIG.get("use_ssl", False)

        if use_ssl:
            server = smtplib.SMTP_SSL(smtp_server, smtp_port)
        else:
            server = smtplib.SMTP(smtp_server, smtp_port)
            if SCHEDULED_EMAIL_CONFIG.get("use_tls"):
                server.starttls()

        server.login(SCHEDULED_EMAIL_CONFIG["sender_email"], SCHEDULED_EMAIL_CONFIG["sender_password"])
        server.sendmail(
            SCHEDULED_EMAIL_CONFIG["sender_email"],
            receivers,
            msg.as_string()
        )
        server.quit()
        print(f"[INFO] 定时测试报告已发送到: {', '.join(receivers)}")
        return True
    except Exception as e:
        print(f"[ERROR] 定时任务邮件发送失败: {e}")
        return False


def generate_html_report(data_type, results, output_dir, timestamp, region_names, is_epo=True):
    """
    生成 HTML 格式的测试报告

    Args:
        data_type: 数据类型 "eph" 或 "epo"
        results: 测试结果列表
        output_dir: 输出目录
        timestamp: 测试时间戳
        region_names: 区域名称列表
        is_epo: 是否为 EPO 测试

    Returns:
        (html_content, text_content): HTML 和纯文本内容
    """
    EPO_THEORY_15 = 984
    EPO_THEORY_17 = 1110

    # 统计信息
    total_tests = len(results)
    success_count = sum(1 for r in results if r[3])  # r[3] = url_success
    fail_count = total_tests - success_count

    # 生成 HTML
    html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <title>Navease API 测试报告</title>
    <style>
        body {{ font-family: Arial, sans-serif; margin: 20px; background-color: #f5f5f5; }}
        .container {{ max-width: 1200px; margin: 0 auto; background-color: white; padding: 20px; box-shadow: 0 2px 4px rgba(0,0,0,0.1); }}
        h1 {{ color: #333; border-bottom: 2px solid #4CAF50; padding-bottom: 10px; }}
        h2 {{ color: #555; margin-top: 30px; }}
        .summary {{ background-color: #e8f5e9; padding: 15px; border-radius: 5px; margin: 20px 0; }}
        .summary-item {{ display: inline-block; margin-right: 30px; }}
        .success {{ color: #4CAF50; font-weight: bold; }}
        .fail {{ color: #f44336; font-weight: bold; }}
        table {{ border-collapse: collapse; width: 100%; margin: 20px 0; }}
        th, td {{ border: 1px solid #ddd; padding: 12px; text-align: center; }}
        th {{ background-color: #4CAF50; color: white; }}
        tr:nth-child(even) {{ background-color: #f2f2f2; }}
        tr:hover {{ background-color: #ddd; }}
        .region-section {{ margin: 30px 0; }}
        .timestamp {{ color: #888; font-size: 14px; }}
        .footer {{ margin-top: 30px; padding-top: 20px; border-top: 1px solid #ddd; color: #888; font-size: 12px; }}
    </style>
</head>
<body>
    <div class="container">
        <h1>{EMAIL_CONFIG.get('subject_prefix', '[Navease测试报告]')} {data_type.upper()} 数据获取测试</h1>
        <p class="timestamp">测试时间: {timestamp}</p>

        <div class="summary">
            <h2>测试汇总</h2>
            <div class="summary-item">
                <span>数据类型:</span> <strong>{data_type.upper()}</strong>
            </div>
            <div class="summary-item">
                <span>总测试数:</span> <strong>{total_tests}</strong>
            </div>
            <div class="summary-item">
                <span>成功:</span> <span class="success">{success_count}</span>
            </div>
            <div class="summary-item">
                <span>失败:</span> <span class="fail">{fail_count}</span>
            </div>
            <div class="summary-item">
                <span>成功率:</span> <strong>{success_count*100//total_tests if total_tests > 0 else 0}%</strong>
            </div>
        </div>
"""

    # 按区域分组显示结果
    for region in region_names:
        region_results = [r for r in results if r[0].startswith(region)]
        if not region_results:
            continue

        html += f"""
        <div class="region-section">
            <h2>🌍 {region}</h2>
            <table>
                <tr>
                    <th>位置</th>
                    <th>系统</th>
                    <th>状态</th>
                    <th>文件大小</th>
"""
        if is_epo:
            html += "                    <th>卫星数</th>\n                    <th>历元数</th>\n"
        else:
            html += "                    <th>卫星数</th>\n"
        html += "                </tr>\n"

        for name, sys_label, size, url_success, num_sat, total_epo, sat_ids, sat_detail, url, lon, lat in region_results:
            status = '<span class="success">成功</span>' if url_success else '<span class="fail">失败</span>'
            size_str = f"{size/1024:.1f} KB" if size else "-"
            sat_str = str(num_sat) if num_sat > 0 else "-"
            ep_str = str(total_epo) if is_epo and total_epo > 0 else "-"

            html += f"""
                <tr>
                    <td>{name}</td>
                    <td>{sys_label}</td>
                    <td>{status}</td>
                    <td>{size_str}</td>
                    <td>{sat_str}</td>
"""
            if is_epo:
                html += f"                    <td>{ep_str}</td>\n"
            html += "                </tr>\n"

        html += "            </table>\n        </div>\n"

    # 失败区域详情
    failed_results = [r for r in results if not r[3]]
    if failed_results:
        html += """
        <div class="region-section">
            <h2>⚠️ 失败详情</h2>
            <table>
                <tr>
                    <th>位置</th>
                    <th>系统</th>
                    <th>坐标</th>
                </tr>
"""
        for name, sys_label, size, url_success, num_sat, total_epo, sat_ids, sat_detail, url, lon, lat in failed_results:
            html += f"""
                <tr>
                    <td>{name}</td>
                    <td>{sys_label}</td>
                    <td>({lat}, {lon})</td>
                </tr>
"""
        html += "            </table>\n        </div>\n"

    # 关闭 HTML
    html += """
        <div class="footer">
            <p>本报告由 Navease API 测试系统自动生成</p>
            <p>详细数据请查看: """ + output_dir + """</p>
        </div>
    </div>
</body>
</html>
"""

    # 生成纯文本版本
    text = f"""
Navease API 测试报告 - {data_type.upper()} 数据获取测试
测试时间: {timestamp}
{'='*50}

测试汇总:
  数据类型: {data_type.upper()}
  总测试数: {total_tests}
  成功: {success_count}
  失败: {fail_count}
  成功率: {success_count*100//total_tests if total_tests > 0 else 0}%

"""

    for region in region_names:
        region_results = [r for r in results if r[0].startswith(region)]
        if not region_results:
            continue
        text += f"\n{region}:\n"
        for name, sys_label, size, url_success, num_sat, total_epo, sat_ids, sat_detail, url, lon, lat in region_results:
            status = "成功" if url_success else "失败"
            size_str = f"{size/1024:.1f} KB" if size else "-"
            text += f"  {name}/{sys_label}: {status}, {size_str}"
            if is_epo:
                text += f", {num_sat}颗, {total_epo}历元"
            text += "\n"

    if failed_results:
        text += "\n失败详情:\n"
        for name, sys_label, size, url_success, num_sat, total_epo, sat_ids, sat_detail, url, lon, lat in failed_results:
            text += f"  {name}/{sys_label}: ({lat}, {lon})\n"

    return html, text

DEFAULT_CHIP_ID = 0x010203040508  # 6字节 chipId（大端）
DEFAULT_K_VER = 0  # k_ver


def _pad_to_length(data: bytes, length: int) -> bytes:
    if len(data) >= length:
        return data[:length]
    return data + b" " * (length - len(data))


def _base64url_from_bytes(data: bytes) -> str:
    b64 = base64.b64encode(data).decode("ascii")
    return b64.rstrip("=").replace("+", "-").replace("/", "_")


def _generate_sdk_cred_bytes(chip_id: int, k_ver: int, auth_key: bytes, req_nonce: int | None = None) -> bytes:
    """
    SDK Cred (auth_method=0x01)
    cred_ver(1) + auth_method(1) + body(35) + mac(16) = 53 bytes
    body: chipId(6) + k_ver(1) + req_nonce(8) + sw_info(20)
    mac: HMAC-SHA256(auth_key, cred_ver|auth_method|body) 取前16字节
    """
    if req_nonce is None:
        req_nonce = int(time.time() * 1000000) & 0xFFFFFFFFFFFFFFFF

    body = bytearray(35)
    body[0:6] = chip_id.to_bytes(6, byteorder="big")
    body[6] = k_ver & 0xFF
    struct.pack_into(">Q", body, 7, req_nonce)

    data_to_sign = bytearray(2 + len(body))
    data_to_sign[0] = 0x01
    data_to_sign[1] = 0x01
    data_to_sign[2:] = body

    mac_full = hmac.new(auth_key, bytes(data_to_sign), hashlib.sha256).digest()
    mac_16 = mac_full[:16]

    cred = bytearray(53)
    cred[0:37] = data_to_sign
    cred[37:53] = mac_16
    return bytes(cred)


def _generate_sdk_cred_b64(chip_id: int, k_ver: int, auth_key: bytes, req_nonce: int | None = None) -> str:
    return _base64url_from_bytes(_generate_sdk_cred_bytes(chip_id, k_ver, auth_key, req_nonce))


def _generate_ak_sdk_cred_b64(
    app_key: str,
    chip_id: int,
    k_ver: int,
    app_secret: bytes,
    auth_key: bytes,
    req_nonce: int | None = None,
) -> str:
    """
    AK+SDK Cred (auth_method=0x03)
    cred_ver(1) + auth_method(1) + body(103) + mac(16) = 121 bytes
    body: app_key(32) + sdk_cred_base64(71)
    mac: HMAC-SHA256(app_secret, cred_ver|auth_method|body) 取前16字节
    """
    sdk_cred_b64 = _generate_sdk_cred_b64(chip_id, k_ver, auth_key, req_nonce)
    ak_bytes = _pad_to_length(app_key.encode("ascii"), 32)
    sdk_bytes = sdk_cred_b64.encode("ascii")
    body = ak_bytes + sdk_bytes

    data_to_sign = bytearray(2 + len(body))
    data_to_sign[0] = 0x01
    data_to_sign[1] = 0x03
    data_to_sign[2:] = body

    mac_full = hmac.new(app_secret, bytes(data_to_sign), hashlib.sha256).digest()
    mac_16 = mac_full[:16]

    cred = bytearray(121)
    cred[0:2 + len(body)] = data_to_sign
    cred[2 + len(body) : 2 + len(body) + 16] = mac_16
    return _base64url_from_bytes(bytes(cred))


def _make_credential(
    app_key: str = APP_KEY,
    app_secret_raw: str = APP_SECRET_RAW,
    auth_key_hex: str = AUTH_KEY_HEX,
    chip_id: int = DEFAULT_CHIP_ID,
    k_ver: int = DEFAULT_K_VER,
    req_nonce: int | None = None,
) -> str:
    """生成 AK+SDK 凭证。app_secret 使用 ASCII 明文字节（与 test_beijing_gnss2 一致），不做 base64 解码。"""
    app_secret = app_secret_raw.encode("ascii")
    auth_key = auth_key_hex.encode("ascii")
    return _generate_ak_sdk_cred_b64(app_key, chip_id, k_ver, app_secret, auth_key, req_nonce)


def _download_file_tag(index=None):
    """生成唯一文件标签（备用）。格式: YYYYMMDD_HHMMSS 或 YYYYMMDD_HHMMSS_01"""
    tag = time.strftime("%Y%m%d_%H%M%S")
    if index is not None:
        tag = f"{tag}_{index:02d}"
    return tag


def _system_from_url(url):
    """从 bundle URL 路径解析系统：/G/ -> GPS, /C/ -> BDS, /E/ -> Galileo, /R/ -> GLONASS, /J/ -> QZSS"""
    if not url:
        return "UNKNOWN"
    u = url.upper()
    if "/G/" in u or "/G/S" in u:
        return "GPS"
    if "/C/" in u or "/C/S" in u:
        return "BDS"
    if "/E/" in u or "/E/S" in u:
        return "Galileo"
    if "/R/" in u or "/R/S" in u:
        return "GLONASS"
    if "/J/" in u or "/J/S" in u:
        return "QZSS"
    return "UNKNOWN"


def _safe_fname(s):
    """文件名安全：去掉或替换非法字符，保留中英文、数字、下划线、横线。"""
    import re
    s = (s or "").strip()
    s = re.sub(r'[/\\:*?"<>|]', "_", s)
    s = re.sub(r'\s+', "_", s)
    return s if s else "unknown"


def _next_eph_basename(location, system, data_type="eph", search_dirs=None):
    """
    生成「位置_系统_数据类型」基名，同名则序号加一。
    在 search_dirs 下查找已存在的 位置_系统_eph.bin / 位置_系统_eph_01.bin，返回下一个可用基名。
    """
    if search_dirs is None:
        search_dirs = (RANGE_DL_DIR, DL_DIR)
    loc = _safe_fname(location)
    sys_ = _safe_fname(system)
    base = f"{loc}_{sys_}_{data_type}"
    seen = set()
    for d in search_dirs:
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            if not (f.startswith(base) and (f.endswith(".bin") or f.endswith(".eph") or f.endswith(".rtcm3"))):
                continue
            # 匹配 base.bin 或 base_01.bin
            rest = f[len(base) :].lstrip("_")
            if rest == "" or rest.startswith("."):
                seen.add(0)
            else:
                num_part = rest.split(".")[0]
                if num_part.isdigit():
                    seen.add(int(num_part))
    if not seen:
        return base
    return f"{base}_{max(seen) + 1:02d}"


def _project_root():
    """项目根目录（navease 的上级，即 kst_rtcm 文件夹）。"""
    return os.path.normpath(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _path_for_rtcm_checker():
    """rtcm_checker 需要 from kst_rtcm.rtcm，即把「项目根所在目录」加入 path，项目根文件夹名即包名 kst_rtcm。"""
    return os.path.normpath(os.path.dirname(_project_root()))


def _parse_bin_to_eph_rtcm3(bin_path):
    """对指定 .bin 调用 RTCM3 解析，同目录生成 .eph 和 .rtcm3。成功返回 True。"""
    import traceback
    bin_path = os.path.abspath(bin_path)
    if not os.path.isfile(bin_path):
        print(f"  解析跳过（文件不存在）: {bin_path}")
        return False
    # rtcm_checker 在项目根；其内部 from kst_rtcm.rtcm 需要把项目根当包 kst_rtcm，即父目录要在 path 中
    root = _project_root()
    parent = _path_for_rtcm_checker()
    for p in (parent, root):
        if p not in sys.path:
            sys.path.insert(0, p)
    try:
        from rtcm_checker import RTCM3Parser
        base = os.path.splitext(bin_path)[0]
        eph_file = base + ".eph"
        rtcm3_file = base + ".rtcm3"
        war_file = base + "_rtcm_parse.war"
        parser = RTCM3Parser()
        parser.debug = False
        parser.set_warning_file(war_file)
        parser.set_eph_file(eph_file)
        parser.set_rtcm3_file(rtcm3_file)
        parser.parse_file(bin_path)
        print(f"  解析完成: {bin_path} -> {eph_file}, {rtcm3_file}")
        return True
    except Exception as e:
        print(f"  解析失败 {bin_path}: {e}")
        traceback.print_exc()
        return False


def _parse_eph_file_for_stats(eph_file_path):
    """
    解析 .eph 文件获取卫星统计信息。
    Returns: (num_satellites, sat_ids, sat_detail) 其中 sat_detail 为 {sat_id: 1}（EPH每星1条记录）
    """
    import json
    sat_ids = []
    sat_detail = {}
    try:
        with open(eph_file_path, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                try:
                    eph = json.loads(line)
                    sat_id = eph.get('prn', '')
                    if sat_id and sat_id not in sat_ids:
                        sat_ids.append(sat_id)
                    sat_detail[sat_id] = sat_detail.get(sat_id, 0) + 1
                except json.JSONDecodeError:
                    continue
        return len(sat_ids), sat_ids, sat_detail
    except Exception as e:
        return 0, [], {}


def _parse_bin_epo_to_ee_txt(bin_path):
    """EPO 专用解析：调用 navease/epo_验证/xh_epo_engine_test.py，将 KSRTCM(.bin) 解码为 EE 文本。
    输出：与 bin 同目录、同 basename 的 .txt（例如 xxx_epo.bin -> xxx_epo.txt）。
    """
    import subprocess
    import traceback
    bin_path = os.path.abspath(bin_path)
    if not os.path.isfile(bin_path):
        print(f"  EPO 解析跳过（文件不存在）: {bin_path}")
        return False
    base = os.path.splitext(bin_path)[0]
    out_txt = base + ".txt"
    script = os.path.join(_NAVEASE_DIR, "epo_验证", "xh_epo_engine_test.py")
    if not os.path.isfile(script):
        print(f"  EPO 解析失败（找不到脚本）: {script}")
        return False
    argv = [
        sys.executable,
        script,
        "--input",
        bin_path,
        "--output-dir",
        os.path.dirname(bin_path),
        "--output-file",
        out_txt,
    ]
    try:
        subprocess.run(argv, cwd=_project_root(), check=True)
        print(f"  EPO 解析完成: {bin_path} -> {out_txt}")
        return True
    except subprocess.CalledProcessError as e:
        print(f"  EPO 解析脚本退出码: {e.returncode}")
        return False
    except Exception as e:
        print(f"  EPO 解析失败 {bin_path}: {e}")
        traceback.print_exc()
        return False


def _parse_bin(bin_path, data_type="eph"):
    data_type = (data_type or "eph").lower()
    if data_type == "epo":
        return _parse_bin_epo_to_ee_txt(bin_path)
    return _parse_bin_to_eph_rtcm3(bin_path)


def _parse_bin_bundle_epo_eph(bin_path):
    """组合数据类型解析：同一 .bin 同时做 EPO+EPH 解析（调用 parse_bundle_epo_eph.py）。"""
    import subprocess
    import traceback
    bin_path = os.path.abspath(bin_path)
    if not os.path.isfile(bin_path):
        print(f"  组合解析跳过（文件不存在）: {bin_path}")
        return False
    base = os.path.splitext(os.path.basename(bin_path))[0]
    out_root = os.path.join(os.path.dirname(bin_path), base + "_parsed")
    script = os.path.join(_NAVEASE_DIR, "epo_验证", "parse_bundle_epo_eph.py")
    if not os.path.isfile(script):
        print(f"  组合解析失败（找不到脚本）: {script}")
        return False
    argv = [
        sys.executable,
        script,
        "-i",
        bin_path,
        "-o",
        out_root,
    ]
    try:
        subprocess.run(argv, cwd=_project_root(), check=True)
        print(f"  组合解析完成: {bin_path} -> {out_root} (epo/ + eph/)")
        return True
    except subprocess.CalledProcessError as e:
        print(f"  组合解析脚本退出码: {e.returncode}")
        return False
    except Exception as e:
        print(f"  组合解析失败 {bin_path}: {e}")
        traceback.print_exc()
        return False


def _range_download_and_parse(url, out_dir, file_tag, data_type="eph"):
    """Range 分片（每片 1KB）下载到 out_dir/<file_tag>.bin 并解析。file_tag 为「位置_系统_eph」或带序号。"""
    os.makedirs(out_dir, exist_ok=True)
    bin_name = f"{file_tag}.bin"
    save_path = os.path.join(out_dir, bin_name)
    print(f"\n[Range 下载] {out_dir} -> {bin_name}")
    from test_cdn_range_download import download_file_in_chunks
    t0 = time.perf_counter()
    chunks = download_file_in_chunks(url, chunk_size=1024, save_path=save_path, verbose=False)
    elapsed = time.perf_counter() - t0
    if not chunks:
        print("  Range 下载未得到数据，跳过解析")
        return False
    total_bytes = sum(len(c) for c in chunks)
    print(f"  Range 下载耗时: {elapsed:.2f}s  ({total_bytes} 字节, {total_bytes/1024/elapsed:.1f} KB/s)")
    return _parse_bin(save_path, data_type=data_type)


def _normal_download_and_parse(url, out_dir, file_tag, data_type="eph"):
    """正常 GET 下载到 out_dir/<file_tag>.bin 并解析。file_tag 为「位置_系统_eph」或带序号。"""
    os.makedirs(out_dir, exist_ok=True)
    bin_name = f"{file_tag}.bin"
    save_path = os.path.join(out_dir, bin_name)
    print(f"\n[正常下载] {out_dir} -> {bin_name}")
    try:
        t0 = time.perf_counter()
        r = requests.get(url, timeout=30)
        r.raise_for_status()
        with open(save_path, "wb") as f:
            f.write(r.content)
        elapsed = time.perf_counter() - t0
        total_bytes = len(r.content)
        print(f"  已保存: {save_path} ({total_bytes} 字节)")
        print(f"  正常下载耗时: {elapsed:.2f}s  ({total_bytes/1024/elapsed:.1f} KB/s)")
    except Exception as e:
        print(f"  正常下载失败: {e}")
        return False
    if (data_type or "").lower() in ("epo,eph", "eph,epo", "bundle"):
        return _parse_bin_bundle_epo_eph(save_path)
    return _parse_bin(save_path, data_type=data_type)


def _download_and_parse_urls(
    download_items,
    file_tag_prefix=None,
    data_type="eph",
    summary_title=None,
    out_dir=None,
    use_range=False,
):
    """
    对 download_items 执行下载并解析。

    download_items 支持两种结构：
    - (label, url)
    - (name, system_label, url)

    file_tag_prefix: 可选，如 "TC-006-eph"，则文件名为 TC-006-eph_位置_系统_eph.bin/.eph
    data_type: "eph" 或 "epo"，用于生成文件名（..._{data_type}）与解析输出名
    out_dir: 仅使用普通下载时的输出目录（默认 DL_DIR）
    use_range: 是否同时做 range_dl（默认 False；TC-006 需求为 False）
    """
    if not download_items:
        print("\n未获得有效下载 URL，跳过自动下载与解析。")
        return

    data_type = (data_type or "eph").lower()
    if out_dir is None:
        out_dir = DL_DIR
    os.makedirs(out_dir, exist_ok=True)

    print("\n" + "=" * 60)
    print("已获得下载 URL，对每个 URL 执行 Range 下载与正常下载并解析")
    print("=" * 60)
    results = []  # [(name, system_label, ok), ...]
    for i, item in enumerate(download_items):
        if len(item) == 3:
            name, system_label, url = item
            name_for_tag = f"{file_tag_prefix}_{name}" if file_tag_prefix else name
            file_tag = _next_eph_basename(name_for_tag, system_label, data_type=data_type, search_dirs=[out_dir])
            label = f"{name} {system_label}"
        else:
            label, url = item
            name, system_label = label, _system_from_url(url)
            label_for_tag = f"{file_tag_prefix}_{label}" if file_tag_prefix else label
            file_tag = _next_eph_basename(label_for_tag, system_label, data_type=data_type, search_dirs=[out_dir])

        print(f"\n--- [{i + 1}/{len(download_items)}] {label} -> {file_tag} ---")
        if use_range:
            _range_download_and_parse(url, RANGE_DL_DIR, file_tag, data_type=data_type)
        ok = _normal_download_and_parse(url, out_dir, file_tag, data_type=data_type)
        results.append((name, system_label, ok))

    if use_range:
        print(f"\nRange 下载目录: {RANGE_DL_DIR}")
    print(f"正常下载目录: {out_dir}")
    _print_tc006_summary(results, title=(summary_title or "TC-006 总结：下载并解析"))


def _print_tc006_summary(tc006_results, title="TC-006 总结：下载并解析"):
    """tc006_results = [(name, system_label, ok), ...]，打印成功/失败总结。"""
    if not tc006_results:
        return
    ok_list = [(n, s) for n, s, ok in tc006_results if ok]
    fail_list = [(n, s) for n, s, ok in tc006_results if not ok]
    print("\n" + "=" * 60)
    print(title)
    print("=" * 60)
    print(f"  成功 ({len(ok_list)}): " + ", ".join(f"{n}_{s}" for n, s in ok_list) if ok_list else "  成功 (0): 无")
    print(f"  失败 ({len(fail_list)}): " + ", ".join(f"{n}_{s}" for n, s in fail_list) if fail_list else "  失败 (0): 无")
    print("=" * 60)


def _request(params, timeout=10):
    """发 GET 请求，返回 (status_code, content, ksr_parsed)。"""
    r = requests.get(API_BASE_URL, params=params, timeout=timeout)
    content = r.content
    ksr = None
    if r.status_code == 200:
        print(f"  [DEBUG _request] len={len(content)}, starts_with_json={content.startswith(b'{')}")
        print(f"  [DEBUG] content[:50].hex='{content[:50].hex(' ')}'")

    # KSRTCM header: 0xD3(1B) + length(2B) + msgID_h(1B) + msgID_l(1B) + KSMsgID(1B) + pkt_info(1B) = 7B
    # payload 开始位置 = 7，code 在 payload[2:4] = content[9:11] (2B 小端)
    # payload_type 在 payload[4] = content[11]
    if r.status_code == 200 and len(content) >= 11 and not content.startswith(b'{'):
        if content[0] == 0xD3:
            # 先尝试用 parse_ksr_a00_response 解析
            ksr = parse_ksr_a00_response(content)
            # 如果解析成功且有有效的 code，直接返回
            if ksr and ksr.get('valid') and ksr.get('code') is not None:
                return r.status_code, content, ksr

            # 解析失败或无效，直接从 payload 解析 code
            try:
                code = struct.unpack('<H', content[9:11])[0]  # payload[2:4] = code
                payload_type = content[11] if len(content) > 11 else 0
                ttl_sec = struct.unpack('<H', content[12:14])[0] if len(content) > 13 else 0

                # 获取 data 部分
                data = b''
                if len(content) > 15:
                    data = content[15:]

                ksr = {
                    'valid': True,
                    'code': code,
                    'error_desc': _get_error_desc(code),
                    'payload_type': payload_type,
                    'payload_type_desc': 'URL型' if payload_type == 0 else ('直接数据' if payload_type == 1 else '未知'),
                    'ttl_sec': ttl_sec,
                    'url_len': len(data) if payload_type == 0 else 0,
                    'data_len': len(data),
                    'data': data.decode('utf-8', errors='replace') if isinstance(data, bytes) else data,
                    'data_bytes': data,
                }
                print(f"  [DEBUG] 直接解析 code={code}, payload_type={payload_type}, error_desc={_get_error_desc(code)}")
            except Exception as e:
                print(f"  [DEBUG] 直接解析 payload 失败: {e}")

    return r.status_code, content, ksr


def _get_error_desc(code):
    """根据 code 获取错误描述"""
    error_descriptions = {
        0: "成功",
        1001: "数据未就绪",
        1002: "不支持的数据类型",
        1003: "无效参数",
        1004: "内部服务器错误",
        1005: "无可用数据",
        1006: "认证失败",
        1007: "访问拒绝",
        1008: "请求过于频繁",
        1009: "配额已用尽",
        1010: "权限被拒绝",
        1011: "密钥已过期",
        1012: "密钥已禁用",
        1013: "签名验证失败",
        1014: "Nonce 验证失败",
        1015: "时间戳已过期",
        1016: "IP 白名单验证失败",
        1017: "设备数超限",
    }
    return error_descriptions.get(code, f"未知错误码({code})")


def _loc_str(lat, lon):
    return f"{lat},{lon}"


def run_tc001():
    """TC-001 正常鉴权获取下载链接"""
    print("\n" + "=" * 60)
    print("TC-001 正常鉴权获取下载链接")
    print("=" * 60)
    cred = _make_credential()
    params = {"data": "eph", "gnss": "bds", "cred": cred, "loc": _loc_str(39.9, 116.4)}
    print_request_params(params, title="TC-001 请求参数")
    status, content, ksr = _request(params)
    print(f"HTTP 状态码: {status}")
    if ksr and ksr.get("valid"):
        print(f"KSR code:     {ksr['code']} - {ksr.get('error_desc', '')}")
        print(f"payload_type: {ksr['payload_type']} ({ksr['payload_type_desc']})")
        print(f"ttl_sec:      {ksr['ttl_sec']}s")
        print(f"utc_time:     {ksr.get('utc_time_str', '')}")
        if ksr['payload_type'] == 0:
            print(f"url_len:      {ksr['url_len']}")
        else:
            print(f"data_len:     {ksr.get('data_len', 0)}")
        data = ksr.get("data", "")
        if ksr['code'] == 0 and data.startswith("http"):
            print(f"data(URL):    {data}")
            print("是否符合预期: 自行查看 ↑ code=0 且 data 为下载链接 即通过")
        else:
            print(f"data:         {data if data else '(无)'}")
            print("是否符合预期: 请检查上面 code 值")
    else:
        if ksr:
            print(f"KSR code:     {ksr.get('code', 'N/A')} - {ksr.get('error_desc', '')}")
            print(f"payload_type: {ksr.get('payload_type', 'N/A')} ({ksr.get('payload_type_desc', '')})")
        else:
            print("KSR code:     (无有效响应)")
        print(f"响应体(前200字节): {content[:200]}")
    return status, ksr


def run_tc002():
    """TC-002 无效 cred 鉴权：预期 code≠0 且 data 含 AUTH_FAILED 或类似错误文案"""
    print("\n" + "=" * 60)
    print("TC-002 无效 cred 鉴权")
    print("=" * 60)
    params = {"data": "eph", "gnss": "bds", "cred": "invalid_cred_xxx", "loc": _loc_str(39.9, 116.4)}
    print_request_params(params, title="TC-002 请求参数（无效凭证）")
    status, content, ksr = _request(params)
    print(f"HTTP 状态码: {status}")
    if ksr and ksr.get("valid"):
        code = ksr["code"]
        data = (ksr.get("data") or "").strip()
        print(f"KSR code:     {code} - {ksr.get('error_desc', '')} (预期: 非 0)")
        print(f"data:         {data if data else '(无)'}")
        if ksr['code'] == 0:
            print("未通过（预期 code≠0）")
        else:
            print("通过（code 非 0，鉴权失败符合预期）")
    else:
        if ksr:
            print(f"KSR code:     {ksr.get('code', 'N/A')} - {ksr.get('error_desc', '')}")
        else:
            print("KSR code:     (无有效响应)")
        text = content.decode("utf-8", errors="replace")[:200]
        print(f"响应体: {text}")
    return status, ksr


def run_tc003():
    """TC-003 数据类型参数校验（传非法 data，仅支持 eph/epo）"""
    print("\n" + "=" * 60)
    print("TC-003 数据类型参数校验（data=obs 非法值）")
    print("=" * 60)
    cred = _make_credential()
    params = {"data": "obs", "gnss": "bds", "cred": cred, "loc": _loc_str(39.9, 116.4)}
    print_request_params(params, title="TC-003 请求参数（非法数据类型）")
    status, content, ksr = _request(params)
    print(f"HTTP 状态码: {status}")
    if ksr and ksr.get("valid"):
        print(f"KSR code:     {ksr['code']} - {ksr.get('error_desc', '')}")
        print(f"data:         {ksr.get('data', '') or '(无)'}")
    else:
        if ksr:
            print(f"KSR code:     {ksr.get('code', 'N/A')} - {ksr.get('error_desc', '')}")
        else:
            print("KSR code:     (无有效响应)")
        text = content.decode("utf-8", errors="replace")
        print(f"响应体: {text[:500]}" + ("..." if len(text) > 500 else ""))
    print("是否符合预期: 自行查看 ↑ 应返回错误（code≠0 或 4xx）")
    return status, ksr


def run_tc004():
    """TC-004 卫星系统参数校验（gnss 非法值）"""
    print("\n" + "=" * 60)
    print("TC-004 卫星系统参数校验（gnss=unknown_sys）")
    print("=" * 60)
    cred = _make_credential()
    params = {"data": "eph", "gnss": "unknown_sys", "cred": cred, "loc": _loc_str(39.9, 116.4)}
    print_request_params(params, title="TC-004 请求参数（非法 GNSS 系统）")
    status, content, ksr = _request(params)
    print(f"HTTP 状态码: {status}")
    if ksr and ksr.get("valid"):
        print(f"KSR code:     {ksr['code']} - {ksr.get('error_desc', '')}")
        print(f"data:         {ksr.get('data', '') or '(无)'}")
    else:
        if ksr:
            print(f"KSR code:     {ksr.get('code', 'N/A')} - {ksr.get('error_desc', '')}")
        else:
            print("KSR code:     (无有效响应)")
        text = content.decode("utf-8", errors="replace")
        print(f"响应体: {text[:500]}" + ("..." if len(text) > 500 else ""))
    print("是否符合预期: 自行查看 ↑ 应返回错误（code≠0 或 4xx）")
    return status, ksr


def run_tc005_quota_exhausted(
    app_key: str,
    app_secret_raw: str,
    eph_quota: int = 10,
    epo_quota: int = 5,
    gnss_for_eph: str = "bds",
    gnss_for_epo: str = "bds",
):
    """
    TC-005 配额耗尽测试（按套餐规则）：
    - 仅支持 GPS/BDS
    - EPH: eph_quota 次/日
    - EPO: epo_quota 次/日

    实现：分别对 data=eph 与 data=epo 做“quota+1 次”连续请求，观察第 quota+1 次是否失败。
    注意：本脚本按最新 AK+SDK 生成 cred；auth_key 仍使用全局 AUTH_KEY_HEX（与当前基线一致）。
    """
    gnss_for_eph = (gnss_for_eph or "bds").lower()
    gnss_for_epo = (gnss_for_epo or "bds").lower()
    if gnss_for_eph not in ("gps", "bds"):
        gnss_for_eph = "bds"
    if gnss_for_epo not in ("gps", "bds"):
        gnss_for_epo = "bds"

    print("\n" + "=" * 60)
    print("TC-005 配额耗尽测试（EPH/EPO）")
    print("=" * 60)
    print(f"AppKey: {app_key}")
    print(f"套餐规则: EPH={eph_quota} 次，EPO={epo_quota} 次；仅 GPS/BDS")
    print(f"本次测试: EPH(gnss={gnss_for_eph}) 连续 {eph_quota + 1} 次；EPO(gnss={gnss_for_epo}) 连续 {epo_quota + 1} 次")
    print("=" * 60)

    def _run_series(data_type: str, gnss: str, quota: int) -> int:
        success_count = 0
        for i in range(quota + 1):
            cred = _make_credential(
                app_key=app_key,
                app_secret_raw=app_secret_raw,
                req_nonce=(int(time.time() * 1000000) + i),
            )
            params = {"data": data_type, "gnss": gnss, "cred": cred, "loc": _loc_str(39.9, 116.4)}
            print_request_params(params, title=f"TC-005 {data_type.upper()} 第 {i + 1}/{quota + 1} 次请求参数")
            status, content, ksr = _request(params)
            print(f"HTTP 状态码: {status}")
            if ksr and ksr.get("valid"):
                print(f"KSR code:     {ksr['code']} - {ksr.get('error_desc', '')}")
                print(f"payload_type: {ksr['payload_type']} ({ksr['payload_type_desc']})")
                print(f"ttl_sec:      {ksr['ttl_sec']}s")
                if ksr['payload_type'] == 0:
                    print(f"url_len:      {ksr['url_len']}")
                else:
                    print(f"data_len:     {ksr.get('data_len', 0)}")
            url = (str(ksr.get("data") or "").strip() if (ksr and ksr.get("valid")) else "")
            ok = ksr and ksr.get("valid") and ksr.get("code") == 0 and url.startswith("http")
            if ok:
                success_count += 1
                show = (url[:140] + "...") if len(url) > 140 else url
                print(f"  {data_type.upper()} 第 {i + 1:2d} 次: HTTP {status}  code=0  [成功]  URL={show}")
            else:
                code = ksr.get("code", "N/A") if ksr and ksr.get("valid") else "N/A"
                data = (ksr.get("data", "") or content.decode("utf-8", errors="replace")[:120]) if ksr else content[:120]
                print(f"  {data_type.upper()} 第 {i + 1:2d} 次: HTTP {status}  code={code}  [失败/配额耗尽]  data={data}")
            time.sleep(0.2)
        return success_count

    print("\n--- EPH 配额测试 ---")
    eph_ok = _run_series("eph", gnss_for_eph, eph_quota)
    print("\n--- EPO 配额测试 ---")
    epo_ok = _run_series("epo", gnss_for_epo, epo_quota)

    print("\n" + "-" * 60)
    print(f"结果汇总: EPH 成功 {eph_ok}/{eph_quota + 1}；EPO 成功 {epo_ok}/{epo_quota + 1}")
    if eph_ok == eph_quota:
        print("EPH 预期: 前 quota 次成功，第 quota+1 次失败（通过）")
    else:
        print("EPH 预期未完全满足（请结合返回码确认是否为已耗尽/已扣减）")
    if epo_ok == epo_quota:
        print("EPO 预期: 前 quota 次成功，第 quota+1 次失败（通过）")
    else:
        print("EPO 预期未完全满足（请结合返回码确认是否为已耗尽/已扣减）")
    return {"eph_success": eph_ok, "epo_success": epo_ok}


def run_tc007_combined_gnss(data_type="eph"):
    """TC-007 组合 GNSS 系统测试：尝试多种组合参数格式，查看服务端是否支持及返回。
    data_type:
      - eph：组合系统（不含 GLONASS）
      - epo：组合系统（比 eph 多 GLONASS）
    """
    data_type = (data_type or "eph").lower()
    print("\n" + "=" * 60)
    print(f"TC-007 组合 GNSS 系统测试（data={data_type}）")
    print("=" * 60)

    # 组合仅使用英文逗号分隔（用于数据验证，不再测试符号写法）
    combined_cases = [
        ("gps,bds", "GPS+BDS"),
        ("bds,gps", "BDS+GPS（顺序对比）"),
        ("gps,galileo,bds", "GPS+Galileo+BDS"),
        ("gps,bds,galileo,qzss", "GPS+BDS+Galileo+QZSS（四系统）"),
    ]
    if data_type == "epo":
        # EPO 比 EPH 多一项 GLONASS 组合验证
        combined_cases += [
            ("bds,glonass", "BDS+GLONASS"),
            ("gps,bds,glonass", "GPS+BDS+GLONASS"),
            # 追加：与 QZSS 组合的 EPO 验证（仅逗号分隔）
            ("gps,qzss", "GPS+QZSS"),
            ("bds,qzss", "BDS+QZSS"),
            ("galileo,qzss", "Galileo+QZSS"),
            ("glonass,qzss", "GLONASS+QZSS"),
            ("gps,bds,qzss", "GPS+BDS+QZSS"),
            ("gps,glonass,qzss", "GPS+GLONASS+QZSS"),
            ("gps,bds,glonass,qzss", "GPS+BDS+GLONASS+QZSS（四系统含QZSS）"),
        ]
    download_items = []  # [(label, url), ...]
    for gnss_val, desc in combined_cases:
        # 多位置验证：仅对包含 qzss 的组合在多个位置跑（用于判断是否“仅某组合出问题”或“与位置相关”）
        if data_type == "epo" and "qzss" in gnss_val:
            locs = [
                (39.9, 116.4, "北京"),
                (51.5, -0.1, "伦敦"),
                (40.7, -74.0, "纽约"),
                (35.7, 139.7, "东京"),
            ]
        else:
            locs = [(39.9, 116.4, "北京")]

        for lat, lon, loc_name in locs:
            print(f"\n--- loc={loc_name} ({lat},{lon})  gnss={gnss_val!r} ({desc}) ---")
            cred = _make_credential()
            params = {"data": data_type, "gnss": gnss_val, "cred": cred, "loc": _loc_str(lat, lon)}
            print_request_params(params, title=f"TC-007 组合 GNSS 请求参数")
            status, content, ksr = _request(params)
            print(f"HTTP 状态码: {status}")
            if ksr and ksr.get("valid"):
                print(f"KSR code:     {ksr['code']} - {ksr.get('error_desc', '')}")
                print(f"payload_type: {ksr['payload_type']} ({ksr['payload_type_desc']})")
                print(f"ttl_sec:      {ksr['ttl_sec']}s")
                if ksr['payload_type'] == 0:
                    print(f"url_len:      {ksr['url_len']}")
                else:
                    print(f"data_len:     {ksr.get('data_len', 0)}")
                data = ksr.get("data", "")
                if isinstance(data, str) and data.strip().startswith("http"):
                    url = data.strip()
                    print(f"  data: [下载链接] {url[:80]}...")
                    combo_tag = gnss_val.replace(",", "_")
                    download_items.append((f"{loc_name}_{combo_tag}", combo_tag.upper(), url))
                else:
                    print(f"  data: {data}")
            else:
                text = content.decode("utf-8", errors="replace")[:200]
                print(f"KSR code:     (解析失败)")
                print(f"  响应: {text}")
            time.sleep(0.2)
    print("\n是否符合预期: 自行查看 ↑ 若某组合返回 code=0 且 data 为 URL 即表示支持该组合")
    return download_items


def run_tc010(data_type="eph", interval_sec=60):
    """
    TC-010 TTL 存活周期测试：

    测试步骤：
    1. 正常请求获取下载链接，记录 TTL
    2. 每隔 interval_sec 秒用该旧链接下载一次
    3. 直到旧链接不能下载为止
    4. 记录整个存活周期时长

    Args:
        data_type: "eph" 或 "epo"
        interval_sec: 每次下载的间隔时间（秒），默认 60 秒（1分钟）
    Returns:
        dict: {
            "ttl": int,                    # 声明的 TTL 秒数
            "total_duration": float,       # 实际存活总时长（秒）
            "download_count": int,         # 成功下载次数
            "first_fail_at": float,        # 首次失败时的时长（秒），-1 表示未失败
            "first_fail_count": int,       # 首次失败时的下载次数
            "first_fail_expected": bool,   # 首次失败是否符合 TTL 预期
        }
    """
    data_type = (data_type or "eph").lower()
    print("\n" + "=" * 60)
    print(f"TC-010 TTL 存活周期测试（data={data_type}, 间隔={interval_sec}s）")
    print("=" * 60)

    lat, lon = 39.9, 116.4  # 北京
    gnss = "bds"

    # ---- Step 1: 获取下载链接 ----
    print("\n[Step 1] 请求下载链接（TTL）")
    print("-" * 40)
    cred = _make_credential()
    params = {"data": data_type, "gnss": gnss, "cred": cred, "loc": _loc_str(lat, lon)}
    print_request_params(params, title="TC-010 请求参数")
    status, content, ksr = _request(params)
    print(f"HTTP 状态码: {status}")

    if not (ksr and ksr.get("valid") and str(ksr.get("data", "") or "").strip().startswith("http")):
        print("[FAIL] Step 1: 未能获取有效下载 URL")
        print(f"  KSR: code={ksr.get('code')}, data={ksr.get('data', '')[:100] if ksr else 'N/A'}")
        return {"ttl": 0, "total_duration": 0, "download_count": 0}

    old_url = ksr["data"].strip()
    ttl_sec = ksr.get("ttl_sec", 0)
    print(f"获取成功:")
    print(f"  KSR code:     {ksr['code']}")
    print(f"  TTL:          {ttl_sec}s")
    print(f"  下载 URL:     {old_url[:80]}...")

    # ---- Step 2: 循环下载直到失败 ----
    print(f"\n[Step 2] 开始循环下载（每 {interval_sec}s 一次）")
    print("-" * 40)
    print(f"  开始时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"  预期 TTL: {ttl_sec}s")
    print()

    start_time = time.time()
    download_count = 0
    first_fail_at = -1.0
    first_fail_count = 0
    results = []

    while True:
        # 下载
        elapsed = time.time() - start_time
        download_ok = _download_url_and_check(old_url, label=f"#{download_count + 1} ({elapsed:.0f}s)")
        download_count += 1

        record = {
            "count": download_count,
            "elapsed": elapsed,
            "success": download_ok,
        }
        results.append(record)

        if download_ok:
            print(f"  #{download_count:3d} [{elapsed:>8.1f}s] 成功")
        else:
            print(f"  #{download_count:3d} [{elapsed:>8.1f}s] 失败 ***")
            if first_fail_at < 0:
                first_fail_at = elapsed
                first_fail_count = download_count
            print("\n  链接已失效，停止测试")
            break

        # 等待下一个间隔
        if download_count > 0:
            elapsed = time.time() - start_time
            remaining = interval_sec - (elapsed % interval_sec)
            if remaining > 0 and remaining < interval_sec:
                time.sleep(remaining)
            else:
                time.sleep(interval_sec)

    # ---- Step 3: 统计结果 ----
    total_duration = time.time() - start_time
    first_fail_expected = (first_fail_at > 0) and (first_fail_at <= ttl_sec + 30)  # 30s 容差

    print("\n" + "=" * 60)
    print("TC-010 测试总结")
    print("=" * 60)
    print(f"  声明 TTL:          {ttl_sec}s")
    print(f"  实际存活时长:      {total_duration:.1f}s ({total_duration/60:.1f} 分钟)")
    print(f"  成功下载次数:      {download_count - (1 if first_fail_at > 0 else 0)}")
    print(f"  总下载尝试次数:    {download_count}")
    print(f"  首次失败时长:      {first_fail_at:.1f}s" if first_fail_at > 0 else "  首次失败时长:      未失败")
    print(f"  是否符合 TTL 预期: {'是' if first_fail_expected else '否（过期延迟）'}")
    print("-" * 40)
    print(f"  测试结束时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")

    return {
        "ttl": ttl_sec,
        "total_duration": total_duration,
        "download_count": download_count,
        "first_fail_at": first_fail_at,
        "first_fail_count": first_fail_count,
        "first_fail_expected": first_fail_expected,
    }


def _download_url_and_check(url, label=None, timeout=30):
    """
    用 requests.get 下载 URL，返回是否成功（状态码 2xx）。
    label: 可选标识字符串，用于日志。
    """
    try:
        r = requests.get(url, timeout=timeout)
        ok = 200 <= r.status_code < 300
        if label:
            print(f"  [{label}] HTTP {r.status_code}, {len(r.content)} 字节")
        return ok
    except requests.exceptions.RequestException as e:
        if label:
            print(f"  [{label}] 下载异常: {e}")
        return False


# TC-006 仅国内/国外城市：只测 BDS
TC006_OTHER_LOCATIONS = [
    (39.9, 116.4, "北京"),
    (31.2, 121.5, "上海"),
    (40.7, -74.0, "纽约"),
    (51.5, -0.1, "伦敦"),
    (35.7, 139.7, "东京"),
]
# TC-006 极端位置：测五系统（GPS/BDS/Galileo/QZSS/GLONASS）
TC006_EXTREME_LOCATIONS = [
    (-90.0, 0.0, "南极"),
    (90.0, 0.0, "北极"),
    (0.0, -160.0, "太平洋公海"),
    (10.0, -30.0, "大西洋公海"),
    (-27.1, -109.4, "复活节岛附近"),
    (3.2, 73.0, "马尔代夫附近"),
]

# TC-006 遍历系统：
# - EPH：四系统（GPS/BDS/Galileo/QZSS）
# - EPO：五系统（GPS/BDS/Galileo/QZSS/GLONASS）
TC006_SYSTEMS_EPH = [
    ("gps", "GPS"),
    ("bds", "BDS"),
    ("galileo", "Galileo"),
    ("qzss", "QZSS"),
]
TC006_SYSTEMS_EPO = TC006_SYSTEMS_EPH + [
    ("glonass", "GLONASS"),
]


def run_tc006(data_type="eph"):
    """TC-006 多位置测试：
    - 国内/国外城市：仅 BDS
    - 极端位置：GPS/BDS/Galileo/QZSS/GLONASS
    data_type: "eph" 或 "epo"
    返回 [(name, system_label, url), ...]（仅含有效 http URL）。

    label 命名对齐 TC-007：
    - 城市：{位置}_{gnss} 例如 北京_bds
    - 极端：{位置}_{gnss} 例如 南极_qzss
    """
    print("\n" + "=" * 60)
    print(f"TC-006 多位置测试（data={data_type}；城市仅BDS，极端位置五系统含GLONASS）")
    print("=" * 60)
    collected = []
    # 国内/国外城市：仅 BDS
    for lat, lon, name in TC006_OTHER_LOCATIONS:
        print(f"\n--- 位置: {name} ({lat}, {lon}) BDS ---")
        cred = _make_credential()
        params = {"data": data_type, "gnss": "bds", "cred": cred, "loc": _loc_str(lat, lon)}
        print_request_params(params, title=f"TC-006 位置 {name} BDS 请求参数")
        status, content, ksr = _request(params)
        print(f"HTTP 状态码: {status}")
        if ksr and ksr.get("valid"):
            print(f"KSR code:     {ksr['code']} - {ksr.get('error_desc', '')}")
            print(f"payload_type: {ksr['payload_type']} ({ksr['payload_type_desc']})")
            print(f"ttl_sec:      {ksr['ttl_sec']}s")
            if ksr['payload_type'] == 0:
                print(f"url_len:      {ksr['url_len']}")
            else:
                print(f"data_len:     {ksr.get('data_len', 0)}")
            data = ksr.get("data", "")
            if isinstance(data, str) and data.strip().startswith("http"):
                url = data.strip()
                collected.append((f"{name}_bds", "BDS", url))
                print(f"  下载链接: {url}")
            else:
                print(f"  data: {data}")
        else:
            print(f"KSR code:     (解析失败)")
            text = content.decode("utf-8", errors="replace")[:300]
            print(f"  响应: {text}" + ("..." if len(content) > 300 else ""))
        time.sleep(0.3)
    systems = TC006_SYSTEMS_EPH if str(data_type).lower() == "eph" else TC006_SYSTEMS_EPO
    # 极端位置：EPH 四系统；EPO 五系统（含 GLONASS）
    for lat, lon, name in TC006_EXTREME_LOCATIONS:
        for gnss_param, system_label in systems:
            print(f"\n--- 位置: {name} ({lat}, {lon}) {system_label} ---")
            cred = _make_credential()
            params = {"data": data_type, "gnss": gnss_param, "cred": cred, "loc": _loc_str(lat, lon)}
            print_request_params(params, title=f"TC-006 位置 {name} {system_label} 请求参数")
            status, content, ksr = _request(params)
            print(f"HTTP 状态码: {status}")
            if ksr and ksr.get("valid"):
                print(f"KSR code:     {ksr['code']} - {ksr.get('error_desc', '')}")
                print(f"payload_type: {ksr['payload_type']} ({ksr['payload_type_desc']})")
                print(f"ttl_sec:      {ksr['ttl_sec']}s")
                if ksr['payload_type'] == 0:
                    print(f"url_len:      {ksr['url_len']}")
                else:
                    print(f"data_len:     {ksr.get('data_len', 0)}")
                data = ksr.get("data", "")
                if isinstance(data, str) and data.strip().startswith("http"):
                    url = data.strip()
                    collected.append((f"{name}_{gnss_param}", system_label, url))
                    print(f"  下载链接: {url}")
                else:
                    print(f"  data: {data}")
            else:
                print(f"KSR code:     (解析失败)")
                text = content.decode("utf-8", errors="replace")[:300]
                print(f"  响应: {text}" + ("..." if len(content) > 300 else ""))
            time.sleep(0.3)
    print("\n是否符合预期: 自行查看 ↑ 各位置各系统均返回 code=0 且 data 为完整 URL 即通过")
    return collected


# ========== TC-008：五位置 × 单系统+组合系统，组合数据类型单请求（data=epo,eph） ==========
TC008_LOCATIONS = [
    (39.9, 116.4, "北京"),
    (31.2, 121.5, "上海"),
    (40.7, -74.0, "纽约"),
    (51.5, -0.1, "伦敦"),
    (35.7, 139.7, "东京"),
]
# 组合数据类型单请求的用例（单系统 4 + 组合 2），(gnss_param, tag)
TC008_CASES = [
    ("gps", "gps"),
    ("bds", "bds"),
    ("galileo", "galileo"),
    ("qzss", "qzss"),
    ("gps,bds", "gps_bds"),
    ("gps,bds,galileo,qzss", "gps_bds_galileo_qzss"),
]
# 说明：GLONASS 可按需加入组合单请求；当前按你要求保持“单系统+组合系统”主集。


def run_tc008():
    """
    TC-008：五位置 ×（单系统 + 组合系统），每个位置+系统一次请求 data=epo,eph（组合数据类型）；
    下载后对同一包分别执行 EPO 与 EPH 解析（parse_bundle_epo_eph.py）。
    返回 items，每项为 (label, url)。
    """
    print("\n" + "=" * 60)
    print("TC-008 五位置 × 单系统+组合系统，组合数据类型单请求（data=epo,eph）")
    print("=" * 60)
    print(f"位置: {[n for _, _, n in TC008_LOCATIONS]}")
    print(f"组合数据类型用例: {[t for _, t in TC008_CASES]}")
    items = []
    for lat, lon, loc_name in TC008_LOCATIONS:
        for gnss_param, tag in TC008_CASES:
            print(f"\n--- {loc_name}  gnss={gnss_param!r}  data='epo,eph' ---")
            cred = _make_credential()
            params = {"data": "epo,eph", "gnss": gnss_param, "cred": cred, "loc": _loc_str(lat, lon)}
            print_request_params(params, title=f"TC-008 组合数据类型请求参数")
            status, content, ksr = _request(params)
            print(f"HTTP 状态码: {status}")
            if ksr and ksr.get("valid"):
                print(f"KSR code:     {ksr['code']} - {ksr.get('error_desc', '')}")
                print(f"payload_type: {ksr['payload_type']} ({ksr['payload_type_desc']})")
                print(f"ttl_sec:      {ksr['ttl_sec']}s")
                if ksr['payload_type'] == 0:
                    print(f"url_len:      {ksr['url_len']}")
                else:
                    print(f"data_len:     {ksr.get('data_len', 0)}")
                data = ksr.get("data", "")
                if isinstance(data, str) and data.strip().startswith("http"):
                    items.append((f"{loc_name}_{tag}", tag.upper(), data.strip()))
                    print("  URL 已加入（组合包）")
            else:
                print(f"KSR code:     (解析失败)")
                print(f"  响应: {content.decode('utf-8', errors='replace')[:150]}")
            time.sleep(0.2)
    print("\n是否符合预期: 自行查看 ↑ 各位置各系统 data=epo,eph 返回 code=0 且 data 为 URL 即通过")
    return items


# 五位置 × 四系统（GPS/BDS/Galileo/QZSS）遍历：南极、北京、纽约、伦敦、巴黎
TRAVERSE_LOCATIONS = [
    (-90.0, 0.0, "南极"),
    (39.9, 116.4, "北京"),
    (40.7, -74.0, "纽约"),
    (51.5, -0.1, "伦敦"),
    (48.86, 2.35, "巴黎"),
]
# 组合测试：仅北京、纽约 × 四系统（下载 → 解析 → 对比分析）
COMBINED_TEST_LOCATIONS = [
    (39.9, 116.4, "北京"),
    (40.7, -74.0, "纽约"),
]
TRAVERSE_SYSTEMS = [
    ("gps", "GPS"),
    ("bds", "BDS"),
    ("galileo", "Galileo"),
    ("qzss", "QZSS"),
]


def run_traverse_five_locations_four_systems():
    """五位置（南极、北京、纽约、伦敦、巴黎）× 四系统（GPS、BDS、Galileo、QZSS）遍历请求并下载解析到 dl/。"""
    print("\n" + "=" * 60)
    print("五位置 × 四系统 遍历（南极、北京、纽约、伦敦、巴黎 × GPS/BDS/Galileo/QZSS）")
    print("=" * 60)
    download_list = []  # [(位置名, 系统名, url), ...]
    for lat, lon, name in TRAVERSE_LOCATIONS:
        for gnss_param, system_label in TRAVERSE_SYSTEMS:
            print(f"\n--- {name} / {system_label} ---")
            cred = _make_credential()
            params = {"data": "eph", "gnss": gnss_param, "cred": cred, "loc": _loc_str(lat, lon)}
            print_request_params(params, title=f"五位置遍历 {name} {system_label} 请求参数")
            status, content, ksr = _request(params)
            print(f"HTTP 状态码: {status}")
            if ksr and ksr.get("valid"):
                print(f"KSR code:     {ksr['code']} - {ksr.get('error_desc', '')}")
                print(f"payload_type: {ksr['payload_type']} ({ksr['payload_type_desc']})")
                print(f"ttl_sec:      {ksr['ttl_sec']}s")
                if ksr['payload_type'] == 0:
                    print(f"url_len:      {ksr['url_len']}")
                else:
                    print(f"data_len:     {ksr.get('data_len', 0)}")
                data = ksr.get("data", "")
                if isinstance(data, str) and data.strip().startswith("http"):
                    url = data.strip()
                    download_list.append((name, system_label, url))
                    print(f"  HTTP: {status}  KSR code: {ksr['code']}  -> URL 已加入下载列表")
                else:
                    print(f"  HTTP: {status}  KSR code: {ksr['code']}  data: {data}")
            else:
                text = content.decode("utf-8", errors="replace")[:200]
                print(f"  HTTP: {status}  响应: {text}")
            time.sleep(0.3)
    return download_list


# 组合请求的 gnss 参数：一次请求返回四系统（GPS+BDS+Galileo+QZSS）数据
COMBINED_GNSS_PARAM = "gps,bds,galileo,qzss"


# ========== 区域测试：亚太、欧洲、非洲、北美、南美、澳大利亚 ==========
REGION_TEST_LOCATIONS = [
    (39.9, 116.4, "中国_北京"),
    (31.2, 121.5, "中国_上海"),
    (34.3, 108.9, "中国_西安"),
    (29.6, 91.1, "中国_拉萨"),
    (20.0, 110.3, "中国_海口"),
    (45.8, 126.5, "中国_哈尔滨"),
    (35.7, 139.7, "亚太_东京"),
    (1.3, 103.8, "亚太_新加坡"),
    # 中东地区
    (25.2, 55.3, "中东_迪拜"),
    (24.5, 54.4, "中东_阿布扎比"),
    (29.3, 48.0, "中东_科威特"),
    (26.2, 50.6, "中东_巴林"),
    (25.3, 51.5, "中东_卡塔尔"),
    (24.1, 56.4, "中东_马斯喀特"),
    (33.3, 44.4, "中东_巴格达"),
    (31.9, 35.2, "中东_安曼"),
    (33.9, 35.5, "中东_贝鲁特"),
    (36.8, 10.2, "中东_突尼斯"),
    (51.5, -0.1, "欧洲_伦敦"),
    (48.86, 2.35, "欧洲_巴黎"),
    (30.0, 31.0, "非洲_开罗"),
    (-33.9, 15.0, "非洲_温得和克"),  # 南非附近
    # 北美地区
    (40.7, -74.0, "北美_纽约"),
    (37.8, -122.4, "北美_洛杉矶"),
    (34.0, -118.2, "北美_旧金山"),
    (33.4, -112.0, "北美_凤凰城"),
    (41.9, -87.6, "北美_芝加哥"),
    (39.7, -105.0, "北美_丹佛"),
    (47.6, -122.3, "北美_西雅图"),
    (29.8, -95.4, "北美_休斯顿"),
    (25.8, -80.2, "北美_迈阿密"),
    (45.5, -73.6, "北美_蒙特利尔"),
    (43.7, -79.4, "北美_多伦多"),
    (-23.5, -46.6, "南美_圣保罗"),
    (-34.6, -58.4, "南美_布宜诺斯艾利斯"),
    (-33.9, 151.2, "澳大利亚_悉尼"),
    (-37.8, 144.9, "澳大利亚_墨尔本"),
]
REGION_TEST_SYSTEMS = [
    ("gps", "GPS"),
    ("bds", "BDS"),
    ("galileo", "Galileo"),
    ("qzss", "QZSS"),
]

# EPO 专用系统列表（包含 GLONASS）
REGION_TEST_SYSTEMS_EPO = [
    ("gps", "GPS"),
    ("bds", "BDS"),
    ("galileo", "Galileo"),
    ("glonass", "GLONASS"),
    ("qzss", "QZSS"),
]


def run_region_test(data_type="eph", gnss=None, use_scheduled_email=False):
    """
    区域测试：测试亚太、欧洲、非洲、北美、南美、澳大利亚六大区域的 EPH/EPO 文件大小和卫星颗数。
    data_type: "eph" 或 "epo"
    gnss: 指定单一系统，或 None（遍历所有系统）
    use_scheduled_email: True=使用多收件人邮件配置（定时任务），False=使用单人邮件配置（手动测试）
    """
    import requests
    import json
    import datetime
    data_type = (data_type or "eph").lower()
    is_epo = data_type == "epo"

    # 创建以时间和数据类型命名的输出目录
    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    data_folder_name = f"{data_type.upper()}_{timestamp}"
    output_base_dir = os.path.join(_NAVEASE_DIR, "region_test_data")
    output_dir = os.path.join(output_base_dir, data_folder_name)
    raw_data_dir = os.path.join(output_dir, "raw_data")
    parsed_data_dir = os.path.join(output_dir, "parsed_data")

    os.makedirs(raw_data_dir, exist_ok=True)
    os.makedirs(parsed_data_dir, exist_ok=True)

    print(f"\n[INFO] 数据将保存到: {output_dir}")
    print(f"[INFO] 原始数据目录: {raw_data_dir}")
    print(f"[INFO] 解析数据目录: {parsed_data_dir}")

    print("\n" + "=" * 60)
    print(f"区域测试：七大区域 EPH/EPO 文件大小对比（data={data_type}）")
    print("=" * 60)
    print("区域: 中国、亚太、中东、欧洲、非洲、北美、南美、澳大利亚")
    print(f"系统: {gnss if gnss else 'GPS/BDS/Galileo/QZSS 全遍历'}")
    print("=" * 60)

    # 保存测试配置信息
    config_info = {
        "data_type": data_type,
        "timestamp": timestamp,
        "gnss_system": gnss if gnss else "ALL",
        "regions": [(name, lat, lon) for lat, lon, name in REGION_TEST_LOCATIONS],
        "systems": [(gnss, gnss.upper()) for gnss, _ in (REGION_TEST_SYSTEMS_EPO if is_epo else REGION_TEST_SYSTEMS)] if not gnss else [(gnss, gnss.upper())]
    }
    with open(os.path.join(output_dir, "test_config.json"), "w", encoding="utf-8") as f:
        json.dump(config_info, f, ensure_ascii=False, indent=2)

    results = []  # [(区域名(含坐标), 系统, 文件大小, URL是否成功, 卫星颗数, 总历元数, 卫星详情, URL, 经度, 纬度), ...]
    # EPO 使用包含 GLONASS 的系统列表，EPH 使用基础列表
    systems_to_test = [(gnss, gnss.upper())] if gnss else (REGION_TEST_SYSTEMS_EPO if is_epo else REGION_TEST_SYSTEMS)

    # EPO 解码器初始化
    epo_decoder = None
    if is_epo:
        try:
            sys.path.insert(0, os.path.join(_NAVEASE_DIR, "epo_验证"))
            KsrtcmDecoder = __import__('core.ksrtcm_decoder', fromlist=['KsrtcmDecoder']).KsrtcmDecoder
            epo_decoder = KsrtcmDecoder()
            print("[INFO] EPO 解码器已初始化")
        except Exception as e:
            print(f"[WARNING] EPO 解码器初始化失败: {e}")
            print("[INFO] 将只统计文件大小，不解析卫星颗数")

    for lat, lon, name in REGION_TEST_LOCATIONS:
        for gnss_param, system_label in systems_to_test:
            print(f"\n--- {name} / {system_label} ---")
            cred = _make_credential()
            params = {"data": data_type, "gnss": gnss_param, "cred": cred, "loc": _loc_str(lat, lon)}
            print_request_params(params, title=f"区域测试 {name} {system_label} 请求参数")
            status, content, ksr = _request(params)
            print(f"HTTP 状态码: {status}")
            if ksr and ksr.get("valid"):
                print(f"KSR code:     {ksr['code']} - {ksr.get('error_desc', '')}")
                print(f"payload_type: {ksr['payload_type']} ({ksr['payload_type_desc']})")
                print(f"ttl_sec:      {ksr['ttl_sec']}s")
                if ksr['payload_type'] == 0:
                    print(f"url_len:      {ksr['url_len']}")
                else:
                    print(f"data_len:     {ksr.get('data_len', 0)}")

            url_success = False
            url = ""  # 初始化为空字符串，避免使用上次循环残留的值
            size = 0
            num_satellites = 0
            total_epochs = 0
            sat_ids = []
            sat_detail = {}  # {sat_id: epoch_count}

            if ksr and ksr.get("valid") and ksr.get("code") == 0:
                payload_type = ksr.get("payload_type", 0)
                url_len = ksr.get("url_len", 0)
                data_len = ksr.get("data_len", 0)
                data_raw = ksr.get("data", "")
                data_bytes = ksr.get("data_bytes", b"")
                print(f"  [DEBUG] payload_type={payload_type}, url_len={url_len}, data_len={data_len}, data_raw={repr(data_raw[:80])}")
                data_content = None
                
                if payload_type == 0:
                    # URL 型数据
                    url = ksr.get("data", "")
                    if url.startswith("http"):
                        try:
                            r = requests.get(url, timeout=30)
                            r.raise_for_status()
                            size = len(r.content)
                            data_content = r.content
                        except Exception as e:
                            if "404" in str(e) or "Not Found" in str(e):
                                print(f"  链接可能已过期，重新请求...")
                                time.sleep(0.1)
                                cred2 = _make_credential()
                                params2 = {"data": data_type, "gnss": gnss_param, "cred": cred2, "loc": _loc_str(lat, lon)}
                                status2, content2, ksr2 = _request(params2)
                                if ksr2 and ksr2.get("valid") and ksr2.get("code") == 0 and ksr2.get("data", "").startswith("http"):
                                    try:
                                        r2 = requests.get(ksr2.get("data"), timeout=30)
                                        r2.raise_for_status()
                                        size = len(r2.content)
                                        data_content = r2.content
                                        status = status2
                                    except Exception as e2:
                                        print(f"  HTTP {status2}  [重试失败] {e2}")
                                elif ksr2 and ksr2.get("valid") and ksr2.get("code") == 0:
                                    print(f"  HTTP {status2}  KSR code=0  data非URL: {str(ksr2.get('data', ''))[:50]}...")
                            else:
                                print(f"  HTTP {status}  下载失败: {e}")
                    else:
                        print(f"  HTTP {status}  KSR code=0  data非URL: {url[:50]}...")
                elif payload_type == 1:
                    # 直接数据（payload_type=1）
                    data_bytes = ksr.get("data_bytes", b"")
                    if data_bytes:
                        size = len(data_bytes)
                        data_content = data_bytes
                        print(f"  HTTP {status}  KSR code=0  直接数据: {size} bytes ({size/1024:.1f} KB)")
                    else:
                        size = 0
                
                # 处理数据内容（URL下载或直接数据）
                if data_content:
                    # 生成唯一的文件名标识
                    file_id = f"{name}_{system_label}"
                    raw_file_path = os.path.join(raw_data_dir, f"{file_id}.bin")

                    # 保存原始数据
                    with open(raw_file_path, 'wb') as f:
                        f.write(data_content)
                    print(f"    原始数据已保存: {raw_file_path}")

                    # EPO 模式：解析数据获取卫星颗数
                    if is_epo and epo_decoder:
                        try:
                            result = epo_decoder.decode_from_ksrtcm(raw_file_path, os.devnull, skip_crc_error=True)
                            num_satellites = result.get('num_satellites', 0)
                            sat_ids = result.get('satellites', [])
                            sat_detail = result.get('sat_epochs', {})
                            total_epochs = result.get('total_epochs', 0)

                            # 保存解析结果为 JSON
                            parsed_result = {
                                "region": name,
                                "system": system_label,
                                "data_type": "epo",
                                "num_satellites": num_satellites,
                                "total_epochs": total_epochs,
                                "satellites": sat_ids,
                                "sat_epochs": sat_detail,
                                "file_size": size,
                                "ksr_response": {
                                    "payload_type": payload_type,
                                    "url": url if url.startswith("http") else None,
                                    "code": ksr.get("code", 0) if ksr else None
                                }
                            }
                            parsed_file_path = os.path.join(parsed_data_dir, f"{file_id}_parsed.json")
                            with open(parsed_file_path, 'w', encoding='utf-8') as f:
                                json.dump(parsed_result, f, ensure_ascii=False, indent=2)

                            print(f"    解析结果已保存: {parsed_file_path}")
                            print(f"    卫星: {num_satellites}颗  历元: {total_epochs}")
                            print(f"    卫星详情: {sat_detail}")
                            url_success = True
                        except Exception as decode_err:
                            print(f"    [解码失败: {decode_err}]")
                            # 保存解码失败信息
                            error_result = {
                                "region": name,
                                "system": system_label,
                                "data_type": "epo",
                                "error": str(decode_err),
                                "file_size": size
                            }
                            error_file_path = os.path.join(parsed_data_dir, f"{file_id}_error.json")
                            with open(error_file_path, 'w', encoding='utf-8') as f:
                                json.dump(error_result, f, ensure_ascii=False, indent=2)
                            url_success = True
                    # EPH 模式：解析 .eph 文件获取卫星统计信息
                    elif not is_epo:
                        try:
                            import bitstruct
                            root = _project_root()
                            parent = _path_for_rtcm_checker()
                            for p in (parent, root):
                                if p not in sys.path:
                                    sys.path.insert(0, p)
                            from rtcm_checker import RTCM3Parser
                            eph_file = os.path.join(parsed_data_dir, f"{file_id}.eph")
                            rtcm3_file = os.path.join(parsed_data_dir, f"{file_id}.rtcm3")
                            war_file = os.path.join(parsed_data_dir, f"{file_id}_rtcm_parse.war")
                            parser = RTCM3Parser()
                            parser.debug = False
                            parser.set_warning_file(war_file)
                            parser.set_eph_file(eph_file)
                            parser.set_rtcm3_file(rtcm3_file)
                            parser.parse_file(raw_file_path)
                            num_satellites = 0
                            sat_ids = []
                            sat_detail = {}
                            for eph_json in parser.eph_data:
                                sys_name = eph_json.get('sys', 'Unknown')
                                prn = eph_json.get('prn', '')
                                if prn and prn not in sat_ids:
                                    sat_ids.append(prn)
                                    num_satellites += 1
                                if sys_name not in sat_detail:
                                    sat_detail[sys_name] = {}
                                if prn:
                                    sat_detail[sys_name][prn] = sat_detail[sys_name].get(prn, 0) + 1
                            total_epochs = num_satellites

                            # 保存解析结果为 JSON
                            parsed_result = {
                                "region": name,
                                "system": system_label,
                                "data_type": "eph",
                                "num_satellites": num_satellites,
                                "total_epochs": total_epochs,
                                "satellites": sat_ids,
                                "sat_detail": sat_detail,
                                "file_size": size,
                                "output_files": {
                                    "eph": eph_file,
                                    "rtcm3": rtcm3_file
                                },
                                "ksr_response": {
                                    "payload_type": payload_type,
                                    "url": url if url.startswith("http") else None,
                                    "code": ksr.get("code", 0) if ksr else None
                                }
                            }
                            parsed_file_path = os.path.join(parsed_data_dir, f"{file_id}_parsed.json")
                            with open(parsed_file_path, 'w', encoding='utf-8') as f:
                                json.dump(parsed_result, f, ensure_ascii=False, indent=2)

                            if num_satellites > 0:
                                print(f"    解析结果已保存: {parsed_file_path}")
                                print(f"    各系统卫星: {sat_detail}")
                                print(f"    卫星ID列表: {sat_ids}")
                                print(f"    星历数据已保存到: {eph_file}")
                            else:
                                print(f"    [警告: 未解析到卫星数据]")
                            url_success = True
                        except Exception as decode_err:
                            print(f"    [解码失败: {decode_err}]")
                            # 保存解码失败信息
                            error_result = {
                                "region": name,
                                "system": system_label,
                                "data_type": "eph",
                                "error": str(decode_err),
                                "file_size": size
                            }
                            error_file_path = os.path.join(parsed_data_dir, f"{file_id}_error.json")
                            with open(error_file_path, 'w', encoding='utf-8') as f:
                                json.dump(error_result, f, ensure_ascii=False, indent=2)
                            url_success = True
                    else:
                        print(f"  文件大小: {size} bytes ({size/1024:.1f} KB)")
                        url_success = True
            else:
                code = ksr.get("code") if ksr else "N/A"
                print(f"  HTTP {status}  KSR code={code}  请求失败")

            # 记录结果
            results.append((name, system_label, size, url_success, num_satellites, total_epochs, sat_ids, sat_detail, url, lon, lat))

    # 打印汇总
    print("\n" + "=" * 100)
    print("区域测试汇总（文件大小，单位 KB）")
    print("=" * 90)
    print(f"{'区域':<16} {'GPS':>8} {'BDS':>8} {'Galileo':>8} {'GLONASS':>8} {'QZSS':>8}")
    print("-" * 90)

    # 按区域聚合
    region_names = sorted(set(r[0].split("_")[0] for r in results))
    for region in region_names:
        row = f"{region:<16}"
        for sys_name in ["GPS", "BDS", "Galileo", "GLONASS", "QZSS"]:
            found = [r for r in results if r[0].startswith(region) and r[1] == sys_name]
            if found:
                size = found[0][2]
                row += f" {size/1024:>7.1f}" if size else f" {'失败':>8}"
            else:
                row += f" {'-':>8}"
        print(row)

    # EPO 模式：打印卫星颗数和历元数汇总
    if is_epo:
        # 根据文档：15参数预报7天 = 984 bytes/星，17参数 = 1110 bytes/星
        EPO_THEORY_15 = 984   # 15参数，7天，21组
        EPO_THEORY_17 = 1110  # 17参数，7天，21组

        print("\n" + "=" * 130)
        print("EPO 数据量汇总（卫星颗数 / 总历元数 / 实际字节/星 / 理论字节/星）")
        print("=" * 125)
        print(f"{'区域':<14} {'GPS':>14} {'BDS':>14} {'Galileo':>14} {'GLONASS':>14} {'QZSS':>14}")
        print("-" * 125)

        for region in region_names:
            row = f"{region:<14}"
            for sys_name in ["GPS", "BDS", "Galileo", "GLONASS", "QZSS"]:
                found = [r for r in results if r[0].startswith(region) and r[1] == sys_name]
                if found:
                    size = found[0][2]
                    num_sat = found[0][4]
                    total_epo = found[0][5]
                    if num_sat > 0:
                        bytes_per_sat = size // num_sat
                        # GPS/QZSS 用15参数，BDS/Galileo/GLONASS 用17参数
                        theory = EPO_THEORY_15 if sys_name in ["GPS", "QZSS"] else EPO_THEORY_17
                        row += f" {num_sat:>2}颗/{total_epo:>4}/{bytes_per_sat:>4}B/{theory}B"
                    else:
                        row += f" {'-':>14}"
                else:
                    row += f" {'-':>14}"
            print(row)

        # 打印存储空间对比
        print("\n" + "=" * 100)
        print("EPO 存储空间说明（根据文档：15参数=984B/星，17参数=1110B/星，预报7天）")
        print("=" * 100)
        print("注：理论值基于广播星历编码；实际值使用高效二进制编码，约为理论的 70-80%")
        print()

        # 打印每颗卫星的历元详情
        print("\n" + "=" * 100)
        print("EPO 各卫星历元详情")
        print("=" * 100)
        for name, sys_label, size, ok, num_sat, total_epo, sat_ids, sat_detail, url, lon, lat in results:
            if num_sat > 0:
                print(f"\n--- {name} / {sys_label} ({num_sat}颗, {total_epo}历元) ---")
                for sat_id, epochs in sorted(sat_detail.items()):
                    print(f"    {sat_id}: {epochs} 历元")

    # EPH 模式：打印卫星颗数和文件大小汇总
    else:
        print("\n" + "=" * 80)
        print("EPH 数据量汇总（卫星颗数 / 历元数 / 文件大小 / 实际字节/星）")
        print("=" * 80)
        print(f"{'区域':<16} {'GPS':>14} {'BDS':>14} {'Galileo':>14} {'QZSS':>14}")
        print("-" * 80)

        for region in region_names:
            row = f"{region:<16}"
            for sys_name in ["GPS", "BDS", "Galileo", "QZSS"]:
                found = [r for r in results if r[0].startswith(region) and r[1] == sys_name]
                if found:
                    size = found[0][2]
                    num_sat = found[0][4]
                    if num_sat > 0:
                        bytes_per_sat = size // num_sat
                        row += f" {num_sat:>2}颗/{bytes_per_sat:>4}B/{size:>6}B"
                    else:
                        row += f" {'-':>14}"
                else:
                    row += f" {'-':>14}"
            print(row)

        # 打印每颗卫星的详情（按系统分组）
        print("\n" + "=" * 100)
        print("EPH 各卫星详情")
        print("=" * 100)
        for name, sys_label, size, ok, num_sat, total_epo, sat_ids, sat_detail, url, lon, lat in results:
            if num_sat > 0:
                print(f"\n--- {name} / {sys_label} ({num_sat}颗) ---")
                # sat_detail 格式：{系统x颗数: {prn: count}}
                # sat_ids 格式：[完整PRN列表，如 'G01', 'C06', ...]
                if sat_ids:
                    print(f"    卫星ID列表: {', '.join(sorted(sat_ids))}")
                # 按系统分组显示
                sys_groups = {}
                for prn in sat_ids:
                    if prn and len(prn) >= 2:
                        sys_code = prn[0]
                        sys_map = {'G': 'GPS', 'C': 'BDS', 'E': 'GAL', 'J': 'QZSS', 'R': 'GLO'}
                        sys_name = sys_map.get(sys_code, sys_code)
                        if sys_name not in sys_groups:
                            sys_groups[sys_name] = []
                        sys_groups[sys_name].append(prn)
                for sys_name in ['GPS', 'BDS', 'GAL', 'QZSS', 'GLO']:
                    if sys_name in sys_groups:
                        print(f"      {sys_name}: {', '.join(sorted(sys_groups[sys_name]))}")

    # 保存到文件（放到 output_dir 下）
    out_file = os.path.join(output_dir, f"region_summary_{data_type}.csv")

    # 理论存储空间常量（根据文档）
    EPO_THEORY_15 = 984   # 15参数，7天，21组，bytes/星
    EPO_THEORY_17 = 1110  # 17参数，7天，21组，bytes/星

    with open(out_file, "w", encoding="utf-8") as f:
        f.write("区域,经度,纬度,系统,文件大小(字节),成功,卫星颗数,总历元数,实际字节/星,理论字节/星,卫星ID列表,下载URL\n")
        for item in results:
            name, sys_label, size, ok, num_sat, total_epo, sat_list, sat_detail, download_url, lon, lat = item
            actual_per_sat = size // num_sat if num_sat > 0 else 0
            theory_per_sat = EPO_THEORY_15 if sys_label in ["GPS", "QZSS"] else EPO_THEORY_17
            sat_ids_str = ','.join(sat_list) if sat_list else ''
            f.write(f"{name},{lon},{lat},{sys_label},{size},{ok},{num_sat},{total_epo},{actual_per_sat},{theory_per_sat},\"{sat_ids_str}\",\"{download_url}\"\n")
    print(f"\n详细结果已保存到: {out_file}")

    # 发送邮件报告（CSV 附件）
    if use_scheduled_email:
        send_scheduled_report_email(csv_file_path=out_file, data_type=data_type)
    else:
        send_test_report_email(csv_file_path=out_file, data_type=data_type)

    return results


def run_combined_test_beijing_newyork():
    """
    组合测试：北京、纽约 各请求一次「组合系统」数据（gnss=gps,bds,galileo,qzss），
    API 每个位置返回一条组合下载链接，下载 → 解析 → 与标准 RINEX 对比分析。
    """
    print("\n" + "=" * 60)
    print("组合测试：北京 + 纽约，每次请求组合四系统（gnss=gps,bds,galileo,qzss）")
    print("流程：每位置 1 次 API 请求 → 1 个组合数据包 → 下载 → 解析 → 对比分析")
    print("=" * 60)
    download_list = []  # [(位置名, url), ...]
    for lat, lon, name in COMBINED_TEST_LOCATIONS:
        print(f"\n--- {name}（组合四系统）---")
        cred = _make_credential()
        params = {"data": "eph", "gnss": COMBINED_GNSS_PARAM, "cred": cred, "loc": _loc_str(lat, lon)}
        print_request_params(params, title=f"TC-009 组合测试 {name} 请求参数")
        status, content, ksr = _request(params)
        print(f"HTTP 状态码: {status}")
        if ksr and ksr.get("valid"):
            print(f"KSR code:     {ksr['code']} - {ksr.get('error_desc', '')}")
            print(f"payload_type: {ksr['payload_type']} ({ksr['payload_type_desc']})")
            print(f"ttl_sec:      {ksr['ttl_sec']}s")
            if ksr['payload_type'] == 0:
                print(f"url_len:      {ksr['url_len']}")
            else:
                print(f"data_len:     {ksr.get('data_len', 0)}")
            data = ksr.get("data", "")
            if isinstance(data, str) and data.strip().startswith("http"):
                url = data.strip()
                download_list.append((name, url))
                print(f"  -> 组合数据 URL 已加入下载列表")
            else:
                print(f"  data: {data}")
        else:
            print(f"KSR code:     (解析失败)")
            text = content.decode("utf-8", errors="replace")[:200]
            print(f"  响应: {text}")
        time.sleep(0.3)

    if not download_list:
        print("\n未获得任何下载 URL，跳过下载与对比。")
        return

    print("\n" + "=" * 60)
    print("开始下载并解析到 dl/（每个位置一个组合文件）")
    print("=" * 60)
    eph_paths = []
    for i, (name, url) in enumerate(download_list):
        file_tag = _next_eph_basename(name, "组合", data_type="eph", search_dirs=[DL_DIR])
        print(f"\n--- [{i + 1}/{len(download_list)}] {name} 组合 -> {file_tag} ---")
        ok = _normal_download_and_parse(url, DL_DIR, file_tag)
        eph_path = os.path.join(DL_DIR, file_tag + ".eph")
        if os.path.isfile(eph_path):
            eph_paths.append(eph_path)
    print(f"\n下载目录: {DL_DIR}")

    if not eph_paths:
        print("未生成任何 .eph 文件，跳过对比分析。")
        return

    # 对比分析：与标准 RINEX 对比，输出报告
    rinex_candidates = [
        os.path.join(_NAVEASE_DIR, "dl", "BRDC00WRD_S_20260640000_01D_MN (5).rnx"),
        os.path.join(_NAVEASE_DIR, "dl", "3.5", "BRDC00WRD_S_20260640000_01D_MN (4).rnx"),
        os.path.join(_NAVEASE_DIR, "BRDC00WRD_S_20260640000_01D_MN.rnx"),
    ]
    rinex_file = None
    for p in rinex_candidates:
        if os.path.isfile(p):
            rinex_file = p
            break
    if not rinex_file:
        print("未找到标准 RINEX 文件，跳过对比。请将 BRDC00WRD_*.rnx 放在 navease/ 或 navease/dl/3.5/。")
        return

    compare_out = os.path.join(DL_DIR, "compare_result_combined.txt")
    script_compare = os.path.join(_NAVEASE_DIR, "compare_eph_with_rinex.py")
    argv_compare = (
        [sys.executable, script_compare]
        + eph_paths
        + ["--rinex", rinex_file, "--show-diff", "--detail", "--output", compare_out]
    )
    print("\n" + "=" * 60)
    print("开始对比分析（Navease .eph vs 标准 RINEX）")
    print("=" * 60)
    import subprocess
    try:
        subprocess.run(argv_compare, cwd=_project_root(), check=True)
        print(f"\n对比结果已写入: {compare_out}")
    except subprocess.CalledProcessError as e:
        print(f"\n对比脚本退出码: {e.returncode}")
    except Exception as e:
        print(f"\n运行对比失败: {e}")
        import traceback
        traceback.print_exc()


def main_legacy():
    """旧入口（历史保留，不再使用）。当前脚本入口请使用下方 main(argv=None)。"""
    print("该入口已废弃，请使用：python api_tests.py all / 001..009 / list")
    return 0


def _print_test_list():
    print("\n可用用例：")
    for tid, desc in TESTS:
        print(f"  {tid} - {desc}")
    print("\n用法：")
    print("  python api_tests.py list")
    print("  python api_tests.py all")
    print("  python api_tests.py 001")
    print("  python api_tests.py 006-eph")
    print("  python api_tests.py 006-epo")
    print("  python api_tests.py 007-eph")
    print("  python api_tests.py 007-epo")
    print("  python api_tests.py 008     # 五位置×单系统+组合×EPH/EPO")
    print("  python api_tests.py 010     # 过期 ticket 下载验证")
    print("  python api_tests.py combo   # 组合测试（北京+纽约）")
    print("  python api_tests.py traverse # 同 008")
    print("\n区域测试（获取不同区域的 EPH/EPO 文件大小及卫星颗数）：")
    print("  python api_tests.py region-eph  # 七大区域 EPH 文件大小")
    print("  python api_tests.py region-epo  # 七大区域 EPO 文件大小及卫星颗数")
    print("  区域: 中国、亚太、欧洲、非洲、北美、南美、澳大利亚、中东")
    print("  系统: GPS、BDS、GLONASS、Galileo、QZSS（全部 5 大 GNSS 系统）")
    print("  输出: dl/region_test/region_size_eph_YYYYMMDD_HHMMSS.csv / region_size_epo_YYYYMMDD_HHMMSS.csv")
    print("\n可选参数（覆盖凭证配置）：")
    print("  --app-key --app-secret-raw --auth-key-hex --chip-id --k-ver")


TESTS = [
    ("001", "正常鉴权获取下载链接（并自动下载解析）"),
    ("002", "无效 cred 鉴权"),
    ("003", "参数校验：data 非法值（data=obs）"),
    ("004", "参数校验：gnss 非法值（gnss=unknown_sys）"),
    ("005", "配额耗尽：EPH/EPO 连续请求直至超额（仅 GPS/BDS；需指定 app_key/app_secret_raw）"),
    ("006-eph", "TC-006-eph：多位置 EPH（城市 BDS + 极端位置四系统）并自动下载解析"),
    ("006-epo", "TC-006-epo：多位置 EPO（城市 BDS + 极端位置五系统含GLONASS）并自动下载解析"),
    ("007-eph", "TC-007-eph：组合 GNSS 参数格式测试（data=eph，不含GLONASS）"),
    ("007-epo", "TC-007-epo：组合 GNSS 参数格式测试（data=epo，含GLONASS组合）"),
    ("008", "TC-008：五位置 × 单系统+组合系统，data=epo,eph 单请求组合包并分别解析"),
    ("009", "组合测试（北京+纽约）下载解析并对比 RINEX"),
    ("010", "TC-010：过期 ticket 下载验证（TTL 过期后链接失效 + 重新请求验证恢复）"),
    ("region", "区域测试：七大区域（亚太/欧洲/非洲/北美/南美/澳大利亚/中东）EPH 文件大小对比"),
    ("region-epo", "区域测试：七大区域 EPO 文件大小及卫星颗数对比"),
]


def _set_credential_overrides(args):
    global APP_KEY, APP_SECRET_RAW, AUTH_KEY_HEX, DEFAULT_CHIP_ID, DEFAULT_K_VER
    if args.app_key:
        APP_KEY = args.app_key
    if args.app_secret_raw:
        APP_SECRET_RAW = args.app_secret_raw
    if args.auth_key_hex:
        AUTH_KEY_HEX = args.auth_key_hex
    if args.chip_id is not None:
        DEFAULT_CHIP_ID = int(args.chip_id)
    if args.k_ver is not None:
        DEFAULT_K_VER = int(args.k_ver)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Navease API tests (AK+SDK auth_method=0x03)")
    parser.add_argument("selector", nargs="?", default="all", help="all / list / 001..010 / 006-eph / 006-epo / 007-eph / 007-epo / combo / traverse / region / region-eph / region-epo")
    parser.add_argument("--app-key", dest="app_key", help="覆盖 APP_KEY")
    parser.add_argument("--app-secret-raw", dest="app_secret_raw", help="覆盖 APP_SECRET_RAW（32 位 ASCII 明文）")
    parser.add_argument("--auth-key-hex", dest="auth_key_hex", help="覆盖 AUTH_KEY_HEX（按 ASCII 字节使用）")
    parser.add_argument("--chip-id", dest="chip_id", type=int, help="覆盖 chip_id（整数，6字节范围）")
    parser.add_argument("--k-ver", dest="k_ver", type=int, help="覆盖 k_ver")
    parser.add_argument("--cron", dest="cron", default=None,
                        help="定时执行 cron 表达式（如 '0 9 * * *' 每天9点）")
    parser.add_argument("--cron-once", dest="cron_once", action="store_true",
                        help="配合 --cron 使用，立即执行一次后退出（用于测试）")
    parser.add_argument("--show-cron", dest="show_cron", action="store_true",
                        help="显示 cron 表达式解析结果和下次执行时间")
    parser.add_argument("--show-thresholds", dest="show_thresholds", action="store_true",
                        help="显示报警阈值配置")
    args = parser.parse_args(argv)

    _set_credential_overrides(args)

    # 处理定时任务模式
    if args.show_cron:
        cron_expr = args.cron or CRON_CONFIG["default_cron"]
        print(f"\n[INFO] Cron 表达式: {cron_expr}")
        try:
            parts = parse_cron_expression(cron_expr)
            print(f"[INFO] 分钟: {parts['minute']}")
            print(f"[INFO] 小时: {parts['hour']}")
            print(f"[INFO] 日期: {parts['day']}")
            print(f"[INFO] 月份: {parts['month']}")
            print(f"[INFO] 星期: {parts['weekday']} (0=周一)")
            print(f"[INFO] 下次执行: {get_next_run_display(parts)}")
        except ValueError as e:
            print(f"[ERROR] Cron 解析失败: {e}")
        return

    # 显示报警阈值配置
    if args.show_thresholds:
        print("\n" + "=" * 50)
        print("  报警阈值配置")
        print("=" * 50)
        print(f"\n邮件发送: {'启用' if SCHEDULED_EMAIL_CONFIG.get('enabled') else '禁用'}")
        print(f"收件人: {', '.join(SCHEDULED_EMAIL_CONFIG.get('receiver_emails', []))}")
        print(f"冷却时间: {ALERT_THRESHOLDS.get('alert_email', {}).get('cooldown_minutes', 30)} 分钟")

        print("\nEPH 阈值（卫星数低于此值则报警）:")
        for sys_name, threshold in ALERT_THRESHOLDS.get("eph", {}).items():
            print(f"  - {sys_name.upper()}: {threshold} 颗")

        print("\nEPO 阈值（卫星数低于此值则报警）:")
        for sys_name, threshold in ALERT_THRESHOLDS.get("epo", {}).items():
            print(f"  - {sys_name.upper()}: {threshold} 颗")

        print("\n" + "=" * 50)
        return

    if args.cron:
        run_scheduled_region_tests(args.cron, run_once=args.cron_once)
        return

    sel = (args.selector or "").strip().lower()
    aliases = {
        "combo": "009",
        "combined": "009",
        "traverse": "008",
        "traversal": "008",
        "五位置": "008",
        "组合": "009",
        "组合测试": "009",
        "tc-006-eph": "006-eph",
        "tc006-eph": "006-eph",
        "tc-006-epo": "006-epo",
        "tc006-epo": "006-epo",
        "tc-007-eph": "007-eph",
        "tc007-eph": "007-eph",
        "tc-007-epo": "007-epo",
        "tc007-epo": "007-epo",
        "region": "region",
        "区域": "region",
        "region-eph": "region-eph",
        "region-epo": "region-epo",
    }
    sel = aliases.get(sel, sel)

    if sel in ("list", "ls"):
        _print_test_list()
        return

    def run_one(tid: str):
        if tid == "001":
            status, ksr = run_tc001()
            items = []
            if ksr and ksr.get("valid") and str(ksr.get("data", "") or "").strip().startswith("http"):
                # 传入三元组：(name, system_label, url)，system_label 直接使用请求的 gnss 参数
                items.append(("TC-001", "BDS", (ksr.get("data") or "").strip()))
            _download_and_parse_urls(
                items,
                file_tag_prefix="TC-001",
                data_type="eph",
                summary_title="TC-001 总结：下载并解析",
            )
            return
        if tid == "002":
            run_tc002()
            return
        if tid == "003":
            run_tc003()
            return
        if tid == "004":
            run_tc004()
            return
        if tid == "005":
            # 套餐：EPH 10 次 / EPO 5 次，仅 GPS+BDS
            # 用户提供：AK/AS（作为 APP_KEY / APP_SECRET_RAW）
            run_tc005_quota_exhausted(
                app_key="uqwfdkL65O9w1CHNpf5K09qAmGP8GsAK",
                app_secret_raw="KytHPzUKZs6YXeFEDGT4tCNWVUFxMkAA",
                eph_quota=10,
                epo_quota=5,
                gnss_for_eph="bds",
                gnss_for_epo="bds",
            )
            return
        if tid == "006-eph":
            items = run_tc006(data_type="eph") or []
            out_dir = os.path.join(DL_DIR, "TC-006-eph")
            _download_and_parse_urls(
                items,
                file_tag_prefix="TC-006-eph",
                data_type="eph",
                summary_title="TC-006-eph 总结：下载并解析",
                out_dir=out_dir,
                use_range=True,
            )
            return
        if tid == "006-epo":
            items = run_tc006(data_type="epo") or []
            out_dir = os.path.join(DL_DIR, "TC-006-epo")
            _download_and_parse_urls(
                items,
                file_tag_prefix="TC-006-epo",
                data_type="epo",
                summary_title="TC-006-epo 总结：下载并解析",
                out_dir=out_dir,
                use_range=True,
            )
            return
        if tid == "007-eph":
            items = run_tc007_combined_gnss(data_type="eph") or []
            out_dir = os.path.join(DL_DIR, "TC-007-eph")
            _download_and_parse_urls(
                items,
                file_tag_prefix="TC-007-eph",
                data_type="eph",
                summary_title="TC-007-eph 总结：下载并解析",
                out_dir=out_dir,
                use_range=True,
            )
            return
        if tid == "007-epo":
            items = run_tc007_combined_gnss(data_type="epo") or []
            out_dir = os.path.join(DL_DIR, "TC-007-epo")
            _download_and_parse_urls(
                items,
                file_tag_prefix="TC-007-epo",
                data_type="epo",
                summary_title="TC-007-epo 总结：下载并解析",
                out_dir=out_dir,
                use_range=True,
            )
            return
        if tid == "008":
            items = run_tc008() or []
            out_mix = os.path.join(DL_DIR, "TC-008-mix")
            if items:
                _download_and_parse_urls(
                    items,
                    file_tag_prefix="TC-008-mix",
                    data_type="epo,eph",
                    summary_title="TC-008-mix 总结：组合包下载并分别 EPH/EPO 解析",
                    out_dir=out_mix,
                    use_range=True,
                )
            else:
                print("\n未获得任何下载 URL，跳过下载与解析。")
            return
        if tid == "009":
            run_combined_test_beijing_newyork()
            return
        if tid == "010":
            result = run_tc010(data_type="eph")
            print(f"\nTC-010 最终结果: {result}")
            return
        if tid == "region":
            run_region_test(data_type="eph")
            return
        if tid == "region-eph":
            run_region_test(data_type="eph")
            return
        if tid == "region-epo":
            run_region_test(data_type="epo")
            return
        raise ValueError(f"未知用例: {tid}")

    if sel in ("all", "*"):
        _print_test_list()
        print("\n" + "=" * 60)
        print("开始执行全部用例（001-009）")
        print("=" * 60)
        for tid, desc in TESTS:
            print("\n" + "#" * 80)
            print(f"运行 {tid} - {desc}")
            print("#" * 80)
            try:
                run_one(tid)
            except Exception as e:
                print(f"[FAIL] 用例 {tid} 执行异常: {e}")
                import traceback
                traceback.print_exc()
        return

    # 单用例
    if sel.isdigit():
        sel = sel.zfill(3)
    run_one(sel)


if __name__ == "__main__":
    main()
