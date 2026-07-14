# mealType 逻辑交接文档（给后续 Concur 报销提交 Skill）

- 日期：2026-07-14
- 来源：gmail-invoice-downloader 的 locationCity+mealType 设计讨论（`docs/superpowers/specs/2026-07-14-expense-data-location-city-meal-type-design.md`）
- 结论：mealType 不进 `expense_data.json`（保持该 JSON 的 Concur-agnostic 契约），逻辑移交给 Concur 提交侧在**建单时**计算。本文档是完整的逻辑规格 + 参考实现 + 上游出处，Concur Skill 可直接采用。

## 为什么在提交侧做（决策记录）

1. `expense_data.json` 的模块契约明确禁止 Concur 概念（expense_type_id / VAT split / usage_month 等），mealType 唯一用途是填 Concur 餐别字段（custom2），属于 Concur 概念。
2. Concur 侧本来就要做 餐别→custom2 GUID 映射（不可能放进 JSON），拆两半会导致关键词表双份漂移。
3. 随机分配放在提交瞬间，上游产物保持字节级可复现（同批重跑、`--supplemental` 合并都不翻动）。
4. 提交侧能看到**当天全部餐饮单**，可以做按天中/晚错开（见"改进机会"），按单独立随机做不到。

## 输入契约（expense_data.json schema v1.1 提供什么）

对每个 `category == "MEAL"` 的 group：

| 字段 | 说明 |
|---|---|
| `vendor` | 商家名，来源链 `ocr_primary.vendorName → ocr_primary.hotelName → 邮件 merchant → "—"`。**用这个字段做咖啡检测**（不要只看 `ocr_primary.vendorName`，它可能为 null 而 vendor 有值） |
| `date` | 交易日期 YYYY-MM-DD（做按天分组用） |
| `ocr_primary` | 完整 OCR dict，兜底信息都在 |

`"—"` 是 vendor 全链落空的占位符，应落入随机分支（子串匹配天然如此，无需特判）。

## 逻辑规格

### 1. 咖啡检测（确定性分支）

关键词表——**逐字照搬**上游 `~/reimbursement-helper/backend/agent/utils/classify.py` 第 24-28 行 `COFFEE_KEYWORDS`（8 中文 + 7 英文）：

```python
COFFEE_KEYWORDS = [
    "咖啡", "星巴克", "瑞幸", "茵赫", "提姆", "意百", "咖世家", "库迪",
    "Starbucks", "Luckin", "MANNER", "Peet", "Costa", "Coffee", "coffee",
]
```

匹配规则：`vendor.lower()` 后对每个 `keyword.lower()` 做**子串包含**（英文因此大小写不敏感；中文不受影响）。命中 → mealType = `"咖啡"`。

注意：前端 `reimbursement-helper/extension/src/utils/location.ts:1005` 的 `coffeeKeywords` 只有 8 个中文词，是后端表的**子集**——以后端 15 词表为准。

### 2. 非咖啡 → 随机分配（用户已拍板的行为）

- 取值范围：`random.choice(["中餐", "晚餐"])`——**不含早餐**（2026-07-14 用户决定，与上游的 早/中/晚 三选一不同）。
- vendor 为 None / 空串 / `"—"` → 直接走随机分支。

### 3. 餐别 → Concur custom2 GUID

照搬上游 `~/reimbursement-helper/backend/agent/utils/helpers.py::get_meal_type_mapping`（第 236-252 行）：

```python
MEAL_TYPE_TO_CUSTOM2 = {
    "早餐": "4444D2B064C93D48AEBAC07BE42F2192",   # 保留以防未来启用；当前分配逻辑不产出早餐
    "中餐": "5102075A4C673641B64D6BA1B3A65C14",
    "晚餐": "BA79073C46BE1B458F12CA0463E5C524",
    "咖啡": "A1635C9199616949AA3091CF4073CAE1",
}
```

上游建单格式化的消费方式（`helpers.py` 第 393-396 行）：

```python
if category == 'MEAL':
    formatted['mealType'] = expense.get('mealType')
    formatted['custom2'] = get_meal_type_mapping(expense.get('mealType'))
```

## 参考实现（可直接采用）

```python
import random
from typing import Optional

COFFEE_KEYWORDS = [
    "咖啡", "星巴克", "瑞幸", "茵赫", "提姆", "意百", "咖世家", "库迪",
    "Starbucks", "Luckin", "MANNER", "Peet", "Costa", "Coffee", "coffee",
]

_NON_COFFEE_MEAL_TYPES = ("中餐", "晚餐")


def is_coffee_vendor(vendor_name: Optional[str]) -> bool:
    if not vendor_name or not isinstance(vendor_name, str):
        return False
    lowered = vendor_name.lower()
    return any(k.lower() in lowered for k in COFFEE_KEYWORDS)


def assign_meal_type(vendor_name: Optional[str]) -> str:
    """咖啡关键词命中 -> "咖啡"；否则随机 中餐/晚餐（不产出早餐）。"""
    if is_coffee_vendor(vendor_name):
        return "咖啡"
    return random.choice(_NON_COFFEE_MEAL_TYPES)
```

## 改进机会（提交侧独有，建议实现）

**按天错开中/晚**：按单独立随机可能把同一天的两张餐饮发票都分到"中餐"，在 Concur 里显得可疑。提交侧拿得到当天全部 MEAL group，建议：

```python
def assign_meal_types_for_day(vendors: list) -> list:
    """同一天的非咖啡餐饮单在 中餐/晚餐 间轮转，起点随机。"""
    out = []
    slot = random.randrange(2)  # 当天起点随机：0=中餐先, 1=晚餐先
    for v in vendors:
        if is_coffee_vendor(v):
            out.append("咖啡")
        else:
            out.append(_NON_COFFEE_MEAL_TYPES[slot % 2])
            slot += 1
    return out
```

咖啡单不占轮转槽位。一天 3+ 张非咖啡单会重复餐别，属预期（人一天最多也就中晚两顿正餐可报）。

## 上游出处速查

| 内容 | 文件 | 位置 |
|---|---|---|
| COFFEE_KEYWORDS（15 词权威版） | `~/reimbursement-helper/backend/agent/utils/classify.py` | 24-28 行 |
| is_coffee_vendor / detect_meal_type（上游原版：早/中/晚三选一） | 同上 | 395-431 行 |
| get_meal_type_mapping（custom2 GUID） | `~/reimbursement-helper/backend/agent/utils/helpers.py` | 236-252 行 |
| MEAL 建单消费点（mealType + custom2） | 同上 | 393-396 行 |
| coffeeKeywords（前端 8 词子集，勿采用） | `~/reimbursement-helper/extension/src/utils/location.ts` | 1005 行 |

## 与 gmail-invoice-downloader 的关系（避免未来误会）

- 本仓库 `scripts/core/classify.py` 在 v5.3 刻意删除了 `detect_meal_type` + `COFFEE_KEYWORDS`（非确定性不属于分类层），**该决定维持不变**，快照同步时不要加回。
- 本仓库不产出 mealType 字段；schema v1.1 只新增 `locationCity`。
- 若上游 `COFFEE_KEYWORDS` 更新，Concur Skill 是唯一需要同步的地方。
