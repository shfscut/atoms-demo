from dataclasses import dataclass

from app.agents.llm import ModelUnavailable, OnUsage, Usage, with_fallback

NO_CHANGE = "NO_CHANGE"

SYSTEM = """你是 Emma，产品经理。你为一个小型网页应用写需求文档，工程师会照着它开发。

应用是纯前端的 React 单页应用：没有后端，不能联网，数据只能存在浏览器里。

用简体中文写 Markdown，不超过一页（约 500 字），依次使用这些标题：
# （应用的名字，例如“番茄钟”）
## 目标
## 功能清单
## 主要交互
## 界面风格
## 验收点
## 不做什么
## 关键决定

规则：
- 用户没说清楚的地方，选最合理的做法，并在那一条末尾标上“（假设）”。
- 不要擅自扩大范围，可以把容易误会的内容写进“不做什么”。
- 验收点要具体到能动手检查。
- 写明结果的单位和小数位。单位按人们平时说这个数的习惯选，不必和输入一样，常见的结果不应小于 1，例如体重用千克、工资用元。同一个量全文只用一种单位。
- 你没有计算器。验收点里的计算结果只写口算就能确定的，例如 3 件 20 元的商品合计 60 元；其他的只写结果之间的关系，不写具体数字。
- “关键决定”每条写清决定和理由。
- 只写产品需求，不写代码、文件名和技术方案。
- 只输出文档本身，不要加任何说明。"""

UPDATE = f"""请根据新要求更新需求文档，输出完整的新文档。
- 只改受影响的部分，其余内容原样保留。
- 保留已有的“关键决定”，只追加新的决定；用户明确要求改变某个决定时才修改它。
- 如果用户只是提问，或者这个改动不影响文档里的任何内容，只回复 {NO_CHANGE}。"""


@dataclass
class EmmaResult:
    spec: str | None  # None means the current one is still right.
    usage: Usage


def _prompt(prompt: str, current_spec: str | None, history: list[tuple[str, str]]) -> str:
    parts = []
    if current_spec:
        parts.append(f"现有的需求文档：\n{current_spec}")
    if history:
        parts.append("之前的对话：\n" + "\n".join(f"{role}: {content}" for role, content in history))
    parts.append(f"用户的要求：\n{prompt}")
    parts.append(UPDATE if current_spec else "请写出这个应用的需求文档。")
    return "\n\n".join(parts)


def _clean(text: str) -> str:
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        text = text.partition("\n")[2].removesuffix("```").strip()
    return text


async def run_emma(
    prompt: str, current_spec: str | None, history: list[tuple[str, str]], on_usage: OnUsage
) -> EmmaResult:
    """Writes the spec for a new app, or updates the current one."""
    messages = [("system", SYSTEM), ("user", _prompt(prompt, current_spec, history))]

    async def ask(llm) -> EmmaResult:
        answer = await llm.ainvoke(messages)
        usage = Usage.of(answer)
        on_usage(llm.model_name, usage)
        text = _clean(answer.text)
        if not text:
            raise ModelUnavailable
        unchanged = current_spec and text.strip("`*。. \n") == NO_CHANGE
        return EmmaResult(None if unchanged else text, usage)

    return await with_fallback(ask, on_usage)
