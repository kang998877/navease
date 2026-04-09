# -*- coding: utf-8 -*-
"""
兼容解析「组合 EPO+EPH」bundle：同一条 RTCM 流中同时解析 EPO 与 EPH，结果分别输出。

- EPO：4047 KSRTCM 帧 → KsrtcmDecoder → EE_decoded_<timestamp>.txt，输出到 <out_dir>/epo/
  - 同时将 EE_decoded 转为 .eph 格式，输出到同目录 *_as_eph.eph，便于与 EPH 同格式对比。
- EPH：1019/1020/1042/1044 等星历消息 → RTCM3 解析 → .eph / .rtcm3，输出到 <out_dir>/eph/

用法：
  python parse_bundle_epo_eph.py
  python parse_bundle_epo_eph.py -i "data/bundle (36).bin" -o "data/xh_epo_test_output"
"""
import sys
import subprocess
from pathlib import Path
from datetime import datetime

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_BUNDLE = SCRIPT_DIR / "data" / "bundle (36).bin"
DEFAULT_OUTPUT_DIR = SCRIPT_DIR / "data" / "xh_epo_test_output"

# 子目录名
EPO_SUBDIR = "epo"
EPH_SUBDIR = "eph"


def _run_epo_decode(bundle_path: Path, out_epo_dir: Path) -> bool:
    """调用 xh_epo_engine_test 解析 EPO，输出到 out_epo_dir。"""
    out_epo_dir.mkdir(parents=True, exist_ok=True)
    engine = SCRIPT_DIR / "xh_epo_engine_test.py"
    cmd = [
        sys.executable,
        str(engine),
        "--input", str(bundle_path),
        "--output-dir", str(out_epo_dir),
    ]
    rc = subprocess.run(cmd, cwd=str(SCRIPT_DIR))
    if rc.returncode != 0:
        return False
    # 将 EPO 解码结果（EE_decoded_*.txt）转为 .eph 格式，便于与 EPH 同格式对比
    _convert_epo_to_eph(out_epo_dir)
    return True


def _convert_epo_to_eph(out_epo_dir: Path) -> None:
    """将 out_epo_dir 下最新的 EE_decoded_*.txt 转为同目录的 *_as_eph.eph。"""
    ee_files = sorted(out_epo_dir.glob("EE_decoded_*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not ee_files:
        return
    ee_path = ee_files[0]
    eph_path = out_epo_dir / (ee_path.stem + "_as_eph.eph")
    converter = SCRIPT_DIR / "ee_decoded_to_eph.py"
    if not converter.exists():
        return
    rc = subprocess.run(
        [sys.executable, str(converter), "-i", str(ee_path), "-o", str(eph_path)],
        cwd=str(SCRIPT_DIR),
    )
    if rc.returncode == 0:
        print(f"  EPO 已转为 .eph: {eph_path}")


def _run_eph_parse(bundle_path: Path, out_eph_dir: Path) -> bool:
    """
    解析 EPH：优先使用 rtcm_checker.RTCM3Parser（与 api_tests 一致），
    输出 .eph 和 .rtcm3 到 out_eph_dir。若 rtcm_checker 不可用则尝试 core.rtcm_processor 仅做统计。
    """
    out_eph_dir.mkdir(parents=True, exist_ok=True)
    # 项目根 = navease 的上级（kst_rtcm）；rtcm_checker 需要其父目录在 path 中
    navease_dir = SCRIPT_DIR.parent
    project_root = navease_dir.parent
    parent_for_rtcm = project_root.parent

    for p in (parent_for_rtcm, project_root):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))

    try:
        from rtcm_checker import RTCM3Parser
    except ImportError:
        print("[WARN] rtcm_checker 不可用，尝试使用 epo_验证 内置 RTCM 解析（仅统计 EPH 消息）")
        return _run_eph_parse_fallback(bundle_path, out_eph_dir)

    timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    eph_file = out_eph_dir / f"bundle_eph_{timestamp_str}.eph"
    rtcm3_file = out_eph_dir / f"bundle_eph_{timestamp_str}.rtcm3"
    war_file = out_eph_dir / f"bundle_eph_{timestamp_str}_rtcm_parse.war"

    try:
        parser = RTCM3Parser()
        parser.debug = False
        parser.set_warning_file(str(war_file))
        parser.set_eph_file(str(eph_file))
        parser.set_rtcm3_file(str(rtcm3_file))
        parser.parse_file(str(bundle_path))
        print(f"  EPH 输出: {eph_file}, {rtcm3_file}")
        return True
    except Exception as e:
        print(f"  [FAIL] EPH 解析异常: {e}")
        return False


def _run_eph_parse_fallback(bundle_path: Path, out_eph_dir: Path) -> bool:
    """无 rtcm_checker 时：用 core.rtcm_processor 解析 RTCM，将 EPH 消息统计写入 JSON。"""
    sys.path.insert(0, str(SCRIPT_DIR))
    try:
        from core.rtcm_processor import RTCMProcessor
    except ImportError:
        print("  [SKIP] core.rtcm_processor 不可用，跳过 EPH")
        return False

    with open(bundle_path, "rb") as f:
        data = f.read()
    proc = RTCMProcessor()
    messages = proc.process_data(data)
    stats = proc.parser.get_statistics()
    eph_messages = proc.parser.get_ephemeris_messages()

    timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_json = out_eph_dir / f"eph_messages_{timestamp_str}.json"
    import json
    out_obj = {
        "source": str(bundle_path),
        "statistics": stats,
        "ephemeris_count": len(eph_messages),
        "ephemeris_summary": [
            {"msgtype": m.get_message_type(), "satellite_id": m.get_satellite_id(), "system": m.get_system_type()}
            for m in eph_messages[:200]
        ],
    }
    if len(eph_messages) > 200:
        out_obj["ephemeris_summary_note"] = f"仅前 200 条，共 {len(eph_messages)} 条"
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(out_obj, f, indent=2, ensure_ascii=False)
    print(f"  EPH 统计已写入: {out_json} (共 {len(eph_messages)} 条星历消息)")
    return True


def main():
    import argparse
    ap = argparse.ArgumentParser(
        description="解析 bundle：EPO → epo/，EPH → eph/，结果分别输出"
    )
    ap.add_argument(
        "-i", "--input",
        default=str(DEFAULT_BUNDLE.resolve()),
        help="bundle 文件路径",
    )
    ap.add_argument(
        "-o", "--output-dir",
        default=str(DEFAULT_OUTPUT_DIR),
        help="输出根目录（其下创建 epo/ 与 eph/ 子目录）",
    )
    args = ap.parse_args()

    bundle_path = Path(args.input)
    if not bundle_path.exists():
        print(f"[ERROR] 输入文件不存在: {bundle_path}")
        print("  请将 bundle 放到 epo_验证/data/ 下，或使用 -i 指定")
        sys.exit(1)

    out_root = Path(args.output_dir)
    out_epo = out_root / EPO_SUBDIR
    out_eph = out_root / EPH_SUBDIR

    print("=" * 60)
    print("bundle 组合解析：EPO + EPH，结果分别输出")
    print("=" * 60)
    print(f"  输入:     {bundle_path}")
    print(f"  输出根:   {out_root}")
    print(f"  EPO 目录: {out_epo}")
    print(f"  EPH 目录: {out_eph}")
    print()

    ok_epo = False
    ok_eph = False

    print("--- EPO（4047 KSRTCM → EE_decoded_*.txt）---")
    ok_epo = _run_epo_decode(bundle_path, out_epo)
    print("[OK] EPO 解析完成" if ok_epo else "[FAIL] EPO 解析失败")
    print()

    print("--- EPH（星历消息 → .eph / .rtcm3 或统计 JSON）---")
    ok_eph = _run_eph_parse(bundle_path, out_eph)
    print("[OK] EPH 解析完成" if ok_eph else "[FAIL] EPH 解析跳过或失败")
    print()

    print("=" * 60)
    print("结果汇总")
    print("=" * 60)
    print(f"  EPO: {'成功 → ' + str(out_epo) if ok_epo else '未成功'}")
    print(f"  EPH: {'成功 → ' + str(out_eph) if ok_eph else '未成功'}")
    sys.exit(0 if (ok_epo or ok_eph) else 1)


if __name__ == "__main__":
    main()
