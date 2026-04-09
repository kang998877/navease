#!/usr/bin/env python3
"""
Windows 定时任务设置脚本
用于自动创建 Windows Task Scheduler 任务

用法:
  python setup_scheduled_task.py                    # 交互式创建
  python setup_scheduled_task.py --create           # 使用默认配置创建
  python setup_scheduled_task.py --show              # 显示当前配置
  python setup_scheduled_task.py --delete            # 删除已创建的任务
"""

import os
import sys
import argparse
import subprocess

# 配置
TASK_NAME = "Navease定时测试"
PYTHON_PATH = sys.executable
SCRIPT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "api_tests.py")
WORKING_DIR = os.path.dirname(os.path.abspath(__file__))

# 默认 cron 表达式（会被解析为具体的执行时间）
DEFAULT_CRON = "0 9 * * *"  # 每天9点


def show_current_config():
    """显示当前配置"""
    print("\n" + "=" * 60)
    print("  当前定时任务配置")
    print("=" * 60)
    print(f"  任务名称: {TASK_NAME}")
    print(f"  Python路径: {PYTHON_PATH}")
    print(f"  脚本路径: {SCRIPT_PATH}")
    print(f"  工作目录: {WORKING_DIR}")
    print(f"  默认Cron: {DEFAULT_CRON}")
    print("=" * 60)


def check_task_exists():
    """检查任务是否存在"""
    try:
        result = subprocess.run(
            ["schtasks", "/query", "/tn", TASK_NAME],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, 'CREATE_NO_WINDOW') else 0
        )
        return result.returncode == 0
    except Exception:
        return False


def parse_cron_to_schedule(cron_expr: str) -> dict:
    """
    将 cron 表达式转换为 Windows Task Scheduler 的调度参数
    """
    parts = cron_expr.strip().split()
    if len(parts) != 5:
        raise ValueError(f"Cron 表达式需要5段: {cron_expr}")

    minute, hour, day_of_month, month, day_of_week = parts

    # 解析时间
    hour_val = int(hour) if hour != "*" else 9
    minute_val = int(minute) if minute != "*" else 0

    # 时间格式 HH:MM
    start_time = f"{hour_val:02d}:{minute_val:02d}"

    # 判断调度类型
    schedule_type = "DAILY"  # 默认每天

    if day_of_week != "*":
        schedule_type = "WEEKLY"
    elif day_of_month != "*":
        schedule_type = "MONTHLY"

    return {
        "schedule_type": schedule_type,
        "start_time": start_time,
        "day_of_week": day_of_week,
        "day_of_month": day_of_month,
    }


def create_scheduled_task(cron_expr: str = DEFAULT_CRON):
    """创建定时任务"""
    print(f"\n[INFO] 正在创建定时任务: {TASK_NAME}")
    print(f"[INFO] Cron 表达式: {cron_expr}")

    # 删除已存在的任务
    if check_task_exists():
        print("[INFO] 任务已存在，正在删除...")
        delete_scheduled_task()

    try:
        schedule = parse_cron_to_schedule(cron_expr)
        print(f"[INFO] 调度类型: {schedule['schedule_type']}")
        print(f"[INFO] 执行时间: {schedule['start_time']}")

        # 构建命令
        # 使用 --cron-once 参数让脚本在执行完测试后退出
        cmd = f'"{PYTHON_PATH}" "{SCRIPT_PATH}" --cron "{cron_expr}" --cron-once'

        if schedule["schedule_type"] == "DAILY":
            cmd_parts = [
                "schtasks",
                "/create",
                "/tn", TASK_NAME,
                "/tr", cmd,
                "/sc", "DAILY",
                "/st", schedule["start_time"],
                "/f"  # 如果存在则覆盖
            ]
        elif schedule["schedule_type"] == "WEEKLY":
            # 转换星期格式（Unix: 0-6, Windows: MON-SUN）
            unix_to_win = {"0": "MON", "1": "TUE", "2": "WED", "3": "THU",
                          "4": "FRI", "5": "SAT", "6": "SUN"}
            win_days = []
            for d in schedule["day_of_week"].split(","):
                if d in unix_to_win:
                    win_days.append(unix_to_win[d])
            win_days_str = ",".join(win_days) if len(win_days) > 1 else win_days[0] if win_days else "MON"

            cmd_parts = [
                "schtasks",
                "/create",
                "/tn", TASK_NAME,
                "/tr", cmd,
                "/sc", "WEEKLY",
                "/d", win_days_str,
                "/st", schedule["start_time"],
                "/f"
            ]
        else:
            cmd_parts = [
                "schtasks",
                "/create",
                "/tn", TASK_NAME,
                "/tr", cmd,
                "/sc", "DAILY",
                "/st", schedule["start_time"],
                "/f"
            ]

        print(f"[INFO] 执行命令: {' '.join(cmd_parts)}")

        result = subprocess.run(
            cmd_parts,
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, 'CREATE_NO_WINDOW') else 0
        )

        if result.returncode == 0:
            print("\n" + "=" * 60)
            print("  定时任务创建成功!")
            print("=" * 60)
            print(f"  任务名称: {TASK_NAME}")
            print(f"  执行时间: 每天 {schedule['start_time']}")
            print(f"  命令: {cmd}")
            print("\n可以使用以下命令查看/管理任务:")
            print(f"  schtasks /query /tn \"{TASK_NAME}\"")
            print(f"  schtasks /run /tn \"{TASK_NAME}\"      # 立即运行")
            print(f"  schtasks /end /tn \"{TASK_NAME}\"      # 停止运行")
            print(f"  schtasks /delete /tn \"{TASK_NAME}\" /f  # 删除任务")
            print("=" * 60)
        else:
            print(f"[ERROR] 创建失败: {result.stderr}")
            return False

    except Exception as e:
        print(f"[ERROR] 创建任务时出错: {e}")
        return False

    return True


def delete_scheduled_task():
    """删除定时任务"""
    try:
        result = subprocess.run(
            ["schtasks", "/delete", "/tn", TASK_NAME, "/f"],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, 'CREATE_NO_WINDOW') else 0
        )
        if result.returncode == 0:
            print(f"[INFO] 任务 '{TASK_NAME}' 已删除")
            return True
        else:
            print(f"[WARNING] 删除任务失败: {result.stderr}")
            return False
    except Exception as e:
        print(f"[ERROR] 删除任务时出错: {e}")
        return False


def run_task_now():
    """立即运行任务"""
    try:
        result = subprocess.run(
            ["schtasks", "/run", "/tn", TASK_NAME],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, 'CREATE_NO_WINDOW') else 0
        )
        if result.returncode == 0:
            print(f"[INFO] 任务 '{TASK_NAME}' 已启动")
            return True
        else:
            print(f"[ERROR] 启动任务失败: {result.stderr}")
            return False
    except Exception as e:
        print(f"[ERROR] 启动任务时出错: {e}")
        return False


def main():
    parser = argparse.ArgumentParser(description="Windows 定时任务设置工具")
    parser.add_argument("--create", action="store_true", help="使用默认配置创建定时任务")
    parser.add_argument("--delete", action="store_true", help="删除已创建的定时任务")
    parser.add_argument("--show", action="store_true", help="显示当前配置")
    parser.add_argument("--run", action="store_true", help="立即运行定时任务")
    parser.add_argument("--cron", default=DEFAULT_CRON, help=f"Cron 表达式（默认: {DEFAULT_CRON}）")
    parser.add_argument("--name", default=TASK_NAME, help=f"任务名称（默认: {TASK_NAME}）")
    args = parser.parse_args()

    if args.show:
        show_current_config()
        return

    if args.delete:
        delete_scheduled_task()
        return

    if args.run:
        if check_task_exists():
            run_task_now()
        else:
            print(f"[ERROR] 任务 '{TASK_NAME}' 不存在，请先创建")
        return

    if args.create or args.delete:
        # 如果没有其他操作，显示帮助
        parser.print_help()
        return

    # 交互式模式
    print("\n" + "=" * 60)
    print("  Navease 定时任务设置")
    print("=" * 60)

    show_current_config()

    print("\n选项:")
    print("  1. 创建定时任务（每天执行）")
    print("  2. 创建定时任务（工作日执行）")
    print("  3. 创建定时任务（每周特定日期）")
    print("  4. 立即运行测试")
    print("  5. 删除定时任务")
    print("  6. 显示任务状态")
    print("  0. 退出")

    choice = input("\n请选择 [0-6]: ").strip()

    if choice == "1":
        create_scheduled_task("0 9 * * *")  # 每天9点
    elif choice == "2":
        create_scheduled_task("0 9 * * 1-5")  # 工作日9点
    elif choice == "3":
        print("\n请输入星期（0=周一, 1=周二, ..., 6=周日），多个用逗号分隔:")
        print("例如: 0,2,4 表示周一、三、五")
        days = input("星期: ").strip()
        if days:
            create_scheduled_task(f"0 9 * * {days}")
        else:
            print("[INFO] 已取消")
    elif choice == "4":
        if check_task_exists():
            run_task_now()
        else:
            print(f"[ERROR] 任务 '{TASK_NAME}' 不存在，请先创建")
    elif choice == "5":
        if check_task_exists():
            confirm = input(f"确认删除任务 '{TASK_NAME}'? [y/N]: ").strip().lower()
            if confirm == "y":
                delete_scheduled_task()
        else:
            print(f"[INFO] 任务 '{TASK_NAME}' 不存在")
    elif choice == "6":
        if check_task_exists():
            print(f"[INFO] 任务 '{TASK_NAME}' 已存在")
            subprocess.run(
                ["schtasks", "/query", "/tn", TASK_NAME, "/v"],
                creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, 'CREATE_NO_WINDOW') else 0
            )
        else:
            print(f"[INFO] 任务 '{TASK_NAME}' 不存在")
    else:
        print("[INFO] 已退出")


if __name__ == "__main__":
    main()
