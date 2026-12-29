from __future__ import annotations

from setup_wizard import build_config, write_config


def test_build_config_quick_start_without_discount():
    cfg = build_config(
        shop_name="小王闲置",
        item_name="飓风2无线版耳机",
        quote=269,
        floor=250,
        allow_cut=False,
        max_cut=0,
        assets={"craft": "用过2年，仅耳机无其他配件", "time": "包邮，下单后一天内发出"},
        api_key="sk-test-local",
    )
    shop = cfg["shop"]
    assert shop["name"] == "小王闲置"
    assert shop["current_quote"] == 269
    assert shop["bargain_floor"] == 250
    assert shop["concession"] == {"option": "off", "amount": None}
    assert shop["price_list"][0]["name"] == "飓风2无线版耳机"
    assert shop["price_list"][0]["floor"] == 250
    # 保留一条基准记录，保证问价时插件能报出报价
    assert shop["discount_tiers"] == [{
        "name": "日常标价",
        "condition": "",
        "benefit": "按报价表价格",
    }]
    assert shop["value_assets"]["craft"] == "用过2年，仅耳机无其他配件"
    assert shop["value_assets"]["time"] == "包邮，下单后一天内发出"
    assert cfg["llm"]["api_key"] == "sk-test-local"
    assert cfg["server"]["host"] == "127.0.0.1"


def test_build_config_with_concession():
    cfg = build_config(
        shop_name="小店",
        item_name="头像定制",
        quote=120,
        floor=100,
        allow_cut=True,
        max_cut=6,
        assets={"craft": "手工绘制"},
    )
    shop = cfg["shop"]
    assert shop["concession"] == {"option": "on", "amount": 6}
    assert shop["value_assets"]["craft"] == "手工绘制"
    assert shop["value_assets"]["material"] == ""


def test_build_config_concession_zero_is_off():
    cfg = build_config(
        shop_name="小店",
        item_name="商品",
        quote=100,
        floor=90,
        allow_cut=True,
        max_cut=0,
        assets={"cases": "已卖 10 单"},
    )
    assert cfg["shop"]["concession"] == {"option": "off", "amount": None}


def test_write_config_roundtrip(tmp_path):
    path = tmp_path / "config.json"
    cfg = build_config(
        shop_name="测试店",
        item_name="测试商品",
        quote=88.5,
        floor=80,
        allow_cut=False,
        max_cut=0,
        assets={"after_sale": "可走验货宝"},
    )
    write_config(cfg, path)
    import json
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert loaded["shop"]["current_quote"] == 88.5
    assert loaded["shop"]["value_assets"]["after_sale"] == "可走验货宝"


def test_if_needed_skips_existing_config(tmp_path, monkeypatch):
    from setup_wizard import main
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("XIANYU_HELPER_CONFIG", str(path))
    assert main(["--if-needed"]) == 0


def test_run_wizard_interactive_answers(tmp_path, monkeypatch):
    import json
    import setup_wizard

    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    answers = iter([
        "测试店",       # 店铺名称
        "测试商品",     # 商品名称
        "269",          # 当前报价
        "250",          # 底线
        "n",            # 不让价
        "用了2年",      # 成色
        "",             # 发货
        "",             # 包含内容
        "",             # 售后
        "",             # 案例
    ])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))
    monkeypatch.setattr(setup_wizard.getpass, "getpass", lambda _prompt="": "sk-local")

    path = tmp_path / "config.json"
    assert setup_wizard.run_wizard(path, None) == 0
    cfg = json.loads(path.read_text(encoding="utf-8"))
    assert cfg["shop"]["current_quote"] == 269
    assert cfg["shop"]["bargain_floor"] == 250
    assert cfg["llm"]["api_key"] == "sk-local"
    assert cfg["shop"]["concession"]["option"] == "off"

