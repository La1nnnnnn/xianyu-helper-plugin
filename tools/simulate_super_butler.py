"""模拟 xianyu-super-butler 调用本插件。

请求体按其 app/ai_reply_engine.py:generate_reply 的真实结构拼装（system 提示词 + 议价设置 + 安全边界）。

用法：
  python tools/simulate_super_butler.py "能便宜点吗"
  python tools/simulate_super_butler.py "别家才 60，你这怎么 120" --url http://127.0.0.1:8081
  python tools/simulate_super_butler.py "能便宜点吗" --token my-secret
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from typing import Optional

DEFAULT_BUTLER_PROMPT = (
    "你是一位经验丰富的销售专家，擅长议价。\n"
    "语言要求：简短直接，每句≤10字，总字数≤40字。\n"
    "议价策略：\n"
    "1. 根据议价次数递减优惠：第1次小幅优惠，第2次中等优惠，第3次最大优惠\n"
    "2. 接近最大议价轮数时要坚持底线，强调商品价值\n"
    "3. 优惠不能超过设定的最大百分比和金额\n"
    "4. 语气要友好但坚定，突出商品优势\n"
    "注意：结合商品信息、对话历史和议价设置，给出合适的回复。"
)


def build_payload(
    buyer_message: str,
    *,
    item_title: str = "头像定制 基础款",
    item_price: str = "120",
    item_desc: str = "手绘头像定制，先出草稿确认再上色成稿。",
    bargain_count: int = 0,
    max_bargain_rounds: int = 3,
    max_discount_percent: float = 10,
    max_discount_amount: float = 10,
    seller_rules: str = "",
    history: Optional[list[dict]] = None,
    model: str = "guard",
) -> dict:
    """复刻 super-butler 发给 OpenAI 兼容接口的请求体。"""
    item_desc_block = (
        "商品标题: %s\n商品价格: %s元\n商品描述: %s" % (item_title, item_price, item_desc)
    )
    safety_prompt = (
        "\n\n商品与业务事实：\n%s\n\n议价设置：\n"
        "- 当前议价次数：%s\n"
        "- 最大议价轮数：%s\n"
        "- 最大优惠百分比：%s%%\n"
        "- 最大优惠金额：%s元\n\n"
        "安全边界：\n"
        "- 只能依据上述商品事实回答，不得编造库存、规格、物流或售后承诺。\n"
        "- 付款、发货、退款、收货和订单完成由系统订单状态与自动发货规则处理。\n"
        "- 未经系统确认，不得声称上述操作已成功，也不得要求买家重复付款。\n"
        "- 直接输出适合发送给买家的简短回复，不要解释规则。"
        % (item_desc_block, bargain_count, max_bargain_rounds, max_discount_percent, max_discount_amount)
    )
    system = DEFAULT_BUTLER_PROMPT
    if seller_rules:
        system += "\n\n卖家补充规则：\n" + seller_rules
    system += safety_prompt

    messages: list[dict] = [{"role": "system", "content": system}]
    for msg in history or []:
        messages.append({"role": msg.get("role", "user"), "content": msg.get("content", "")})
    messages.append({"role": "user", "content": buyer_message})
    return {"model": model, "messages": messages, "max_tokens": 2000, "temperature": 0.7}


def send(payload: dict, url: str, token: str = "", timeout: float = 40.0) -> dict:
    endpoint = url.rstrip("/")
    if not endpoint.endswith("/v1/chat/completions"):
        endpoint += "/v1/chat/completions"
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(endpoint, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="模拟 super-butler 调用 xianyu助手插件")
    parser.add_argument("message", help="买家消息")
    parser.add_argument("--url", default="http://127.0.0.1:8081", help="插件地址")
    parser.add_argument("--token", default="", help="与 config.json server.auth_token 相同的 token")
    parser.add_argument("--item", default="头像定制 基础款", help="商品标题")
    parser.add_argument("--price", default="120", help="商品价格")
    parser.add_argument("--bargain-count", type=int, default=0)
    args = parser.parse_args(argv)

    payload = build_payload(args.message, item_title=args.item, item_price=args.price, bargain_count=args.bargain_count)
    try:
        resp = send(payload, args.url, args.token)
    except urllib.error.HTTPError as exc:
        print("HTTP %s: %s" % (exc.code, exc.read().decode("utf-8", "ignore")))
        return 1
    except Exception as exc:
        print("请求失败: %s" % exc)
        return 1
    content = resp["choices"][0]["message"]["content"]
    print("插件回复（super-butler 会把它直接发给买家）：")
    print(content)
    return 0


if __name__ == "__main__":
    sys.exit(main())
