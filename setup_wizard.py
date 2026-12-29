"""首次配置向导：生成/更新本地 config.json。

用法：
  python setup_wizard.py            # 首次填写或重新填写
  python setup_wizard.py --force    # 不询问，直接重新填写
  python setup_wizard.py --if-needed  # 没有 config.json 时才运行（start.bat 使用）

只写入本地 config.json（已在 .gitignore 中），不改业务逻辑。
"""

from __future__ import annotations

import argparse
import copy
import getpass
import json
import math
import os
import sys
from pathlib import Path
from typing import Any, Callable

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = BASE_DIR / "config.json"
EXAMPLE_CONFIG_PATH = BASE_DIR / "config.example.json"

# (value_assets 字段, 给用户看的问题, 示例)
ASSET_QUESTIONS: list[tuple[str, str, str]] = [
    ("craft", "成色 / 材质 / 工艺", "例如：用过 2 年，成色 8 成新；手工绘制"),
    ("time", "发货 / 耗时", "例如：包邮，下单后一天内发出；单张耗时 3 小时"),
    ("process", "包含内容 / 流程", "例如：仅耳机、无其他配件；先确认再发货"),
    ("after_sale", "售后 / 保障", "例如：可走验货宝；7 天可微调"),
    ("cases", "案例 / 其他卖点", "例如：京东购买；已卖 60 多单"),
]


def config_path() -> Path:
    env = os.environ.get("XIANYU_HELPER_CONFIG", "").strip()
    return Path(env).expanduser() if env else DEFAULT_CONFIG_PATH


def load_template() -> dict[str, Any]:
    with EXAMPLE_CONFIG_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def _num_value(n: float) -> int | float:
    f = float(n)
    if abs(f - round(f)) < 1e-9:
        return int(round(f))
    return round(f, 2)


def build_config(
    *,
    shop_name: str,
    item_name: str,
    quote: float,
    floor: float,
    allow_cut: bool,
    max_cut: float,
    assets: dict[str, str],
    api_key: str = "",
    existing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把向导答案写进配置模板；独立成函数方便测试。"""
    cfg = copy.deepcopy(existing) if existing else load_template()
    cfg.setdefault("server", {})
    cfg.setdefault("llm", {})
    shop = cfg.setdefault("shop", {})

    shop["name"] = (shop_name or "").strip() or "我的闲鱼小店"
    shop["current_quote"] = _num_value(quote)
    shop["bargain_floor"] = _num_value(floor)

    if allow_cut and max_cut > 0:
        shop["concession"] = {"option": "on", "amount": _num_value(max_cut)}
    else:
        shop["concession"] = {"option": "off", "amount": None}

    item = (item_name or "").strip() or shop["name"]
    shop["price_list"] = [{
        "name": item,
        "spec": "",
        "price": _num_value(quote),
        "includes": "",
        "floor": _num_value(floor),
    }]

    # 没有实际优惠档时也保留一条“按标价”记录，保证问价时报出当前报价（DS-05 需要优惠档已配置）。
    if not (existing and isinstance(shop.get("discount_tiers"), list) and shop.get("discount_tiers")):
        shop["discount_tiers"] = [{
            "name": "日常标价",
            "condition": "",
            "benefit": "按报价表价格",
        }]

    value_assets = {
        "craft": "",
        "time": "",
        "process": "",
        "material": "",
        "revisions": "",
        "cases": "",
        "after_sale": "",
    }
    for key, _label, _hint in ASSET_QUESTIONS:
        value_assets[key] = str(assets.get(key) or "").strip()
    shop["value_assets"] = value_assets

    if "revision_rules" not in shop:
        shop["revision_rules"] = {
            "enabled": False,
            "included_revisions": 0,
            "extra_revision_fee": None,
            "approximate_state": True,
        }

    if api_key and api_key.strip():
        cfg["llm"]["api_key"] = api_key.strip()
    return cfg


def write_config(cfg: dict[str, Any], path: Path | None = None) -> Path:
    p = path or config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p


def _ask_text(label: str, *, default: str = "", required: bool = False,
              input_fn: Callable[[str], str] | None = None) -> str:
    input_fn = input_fn or input
    suffix = f"（默认：{default}）" if default else ""
    while True:
        raw = input_fn(f"{label}{suffix}: ").strip()
        if raw:
            return raw
        if default:
            return default
        if not required:
            return ""
        print("  这一项需要填写，请再输入一次。")


def _ask_number(label: str, *, default: float | None = None, minimum: float | None = None,
                maximum: float | None = None,
                input_fn: Callable[[str], str] | None = None) -> float:
    input_fn = input_fn or input
    suffix = f"（默认：{_num_value(default)}）" if default is not None else ""
    while True:
        raw = input_fn(f"{label}{suffix}: ").strip()
        raw = raw.replace(",", "").replace("，", "").replace("元", "").replace("￥", "").strip()
        if not raw and default is not None:
            return float(default)
        try:
            val = float(raw)
        except ValueError:
            print("  请输入数字，例如 120 或 99.5。")
            continue
        if not math.isfinite(val):
            print("  请输入正常数字。")
            continue
        if minimum is not None and val < minimum:
            print(f"  不能小于 {_num_value(minimum)}。")
            continue
        if maximum is not None and val > maximum:
            print(f"  不能大于 {_num_value(maximum)}。")
            continue
        return val


def _ask_yes_no(label: str, *, default: bool = False,
                input_fn: Callable[[str], str] | None = None) -> bool:
    input_fn = input_fn or input
    hint = "[Y/n]" if default else "[y/N]"
    while True:
        raw = input_fn(f"{label} {hint}: ").strip().lower()
        if not raw:
            return default
        if raw in ("y", "yes", "是", "要", "1"):
            return True
        if raw in ("n", "no", "否", "不", "0"):
            return False
        print("  请输入 y 或 n。")


def _ask_api_key(existing_key: str, env_has_key: bool) -> str:
    hints = []
    if env_has_key:
        hints.append("检测到环境变量 DEEPSEEK_API_KEY，可留空")
    if existing_key:
        hints.append("已保存过 Key，留空保持不变")
    hint = "；".join(hints) if hints else "直接回车可稍后再填，但没 Key 时所有回复都会走兜底"
    print(f"模型密钥：{hint}")
    while True:
        try:
            raw = getpass.getpass("DeepSeek API Key（输入时不显示，粘贴后按回车）: ").strip()
        except Exception:
            raw = input("DeepSeek API Key: ").strip()
        if raw:
            return raw
        if env_has_key or existing_key:
            return ""
        if _ask_yes_no("先不填 Key，继续吗？", default=True):
            return ""


def _read_existing(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def run_wizard(path: Path, existing: dict[str, Any] | None) -> int:
    old_shop = (existing or {}).get("shop") if isinstance((existing or {}).get("shop"), dict) else {}
    old_item = ""
    if isinstance(old_shop.get("price_list"), list) and old_shop["price_list"]:
        first = old_shop["price_list"][0]
        if isinstance(first, dict):
            old_item = str(first.get("name") or "")
    old_assets = old_shop.get("value_assets") if isinstance(old_shop.get("value_assets"), dict) else {}
    old_conc = old_shop.get("concession") if isinstance(old_shop.get("concession"), dict) else {}
    old_key = str(((existing or {}).get("llm") or {}).get("api_key") or "")

    print("=" * 56)
    print("闲鱼助手插件 · 首次设置")
    print("=" * 56)
    print("只需回答下面几个问题，设置会保存到本机 config.json（不会上传，也不会进 Git）。")
    print("不确定的可以按回车用默认值；卖点请写真实情况，插件只按你写的内容回复。\n")

    shop_name = _ask_text("店铺 / 账号名称", default=str(old_shop.get("name") or "我的闲鱼小店"))
    item_name = _ask_text("主售商品 / 服务名称（买家看到的标题关键词）",
                          default=old_item or "默认商品")

    old_quote = old_shop.get("current_quote")
    quote = _ask_number("当前报价（元）", default=float(old_quote) if old_quote is not None else None,
                        minimum=0)
    old_floor = old_shop.get("bargain_floor")
    floor = _ask_number("最低能接受的价格（元，不会告诉买家）",
                        default=float(old_floor) if old_floor is not None else None,
                        minimum=0, maximum=quote)

    old_allow = str(old_conc.get("option") or "").lower() == "on" and (old_conc.get("amount") or 0) > 0
    allow_cut = _ask_yes_no("买家砍价时，是否允许插件主动让一点价？", default=old_allow)
    max_cut = 0.0
    if allow_cut:
        old_amount = old_conc.get("amount")
        max_cut = _ask_number("最多可以让多少元（填 0 表示不让价）",
                              default=float(old_amount) if old_amount is not None else None,
                              minimum=0, maximum=max(0.0, quote - floor))
        if max_cut <= 0:
            allow_cut = False

    print("\n请填写真实卖点（至少一条，可以写多条；每项直接回车跳过）：")
    assets: dict[str, str] = {}
    while True:
        assets = {}
        for key, label, hint in ASSET_QUESTIONS:
            current = str(old_assets.get(key) or "")
            assets[key] = _ask_text(f"  {label}（{hint}）", default=current)
        if any(v.strip() for v in assets.values()):
            break
        print("  至少填一条真实卖点，否则插件无法正常报价/议价；随便写一句真实情况即可。\n")

    print("")
    api_key = _ask_api_key(old_key, bool(os.environ.get("DEEPSEEK_API_KEY", "").strip()))

    cfg = build_config(
        shop_name=shop_name,
        item_name=item_name,
        quote=quote,
        floor=floor,
        allow_cut=allow_cut,
        max_cut=max_cut,
        assets=assets,
        api_key=api_key,
        existing=existing,
    )
    write_config(cfg, path)

    print("\n" + "=" * 56)
    print(f"设置已保存：{path}")
    print("把插件接到 super-butler：")
    print("  1. 打开 super-butler 的「人工智能回复」页面")
    print("  2. 接口地址填：http://127.0.0.1:8081/v1")
    print("     （如果 super-butler 跑在 Docker 里，填 http://host.docker.internal:8081/v1）")
    print("  3. API Key 填：xianyu-guard")
    print("  4. 模型名称填：xianyu-guard")
    print("  5. 保存后点「测试回复」，发送：这个多少钱")
    print("  6. 如果买家多次问价都被固定话术拒绝，把 super-butler 的「最大议价轮数」调高或关闭")
    print("=" * 56)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="闲鱼助手插件首次配置向导")
    ap.add_argument("--if-needed", action="store_true", help="config.json 已存在时直接跳过")
    ap.add_argument("--force", action="store_true", help="不询问，直接重新填写")
    args = ap.parse_args(argv)

    path = config_path()
    if args.if_needed and not args.force and path.exists():
        return 0

    existing = _read_existing(path)
    if existing is not None and not args.force and not args.if_needed:
        if not _ask_yes_no("检测到已有 config.json，是否重新填写？", default=False):
            print("保持现有配置。")
            return 0
    try:
        return run_wizard(path, existing)
    except (EOFError, KeyboardInterrupt):
        print("\n已取消设置。")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
