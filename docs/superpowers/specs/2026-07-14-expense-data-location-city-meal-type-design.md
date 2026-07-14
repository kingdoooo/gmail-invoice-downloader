# expense_data.json 新增 locationCity + mealType 字段设计

- 日期：2026-07-14
- 状态：已与用户逐项确认，待实现
- Schema 影响：expense_data.json `schema_version` 1.0 → 1.1（纯新增字段，minor 语义）。missing.json 的 schema v1.0 是独立契约，不受影响。

## 背景与动机

expense_data.json 是下游（quick-reimbursement-helper Stage C、outlook-invoice-downloader parity）消费的机器可读产物。当前管线在 Step 6 计算过 `extract_city(ocr, category)` 并存入 `record["city"]`，但该值没有任何消费者——不进 expense_data.json、CSV，也不参与匹配。下游要拿城市只能从 `ocr_primary` 原始字段自行推导。

两个新需求：

1. **locationCity**：group 级城市字段，格式 `"Wuxi, Jiangsu"`（拼音城市 + `", "` + 拼音省份，逗号后带空格）。带省份是为了消除拼音歧义（泰州/台州都是 Taizhou，但分属 Jiangsu/Zhejiang）。
2. **mealType**：MEAL 类 group 的餐段字段。咖啡关键词命中 → `"咖啡"`；否则随机分配 `"中餐"` / `"晚餐"`（不含早餐）。

## 已确认的决策（用户逐项拍板）

| # | 决策点 | 结论 |
|---|--------|------|
| 1 | 城市无法可靠确定时 | 输出 `null`。**不**沿用 `extract_city` 的 `DEFAULT_CITY="杭州"` 静默兜底（项目规范把静默兜底列为反模式）。不因此加 remark_flags。 |
| 2 | 直辖市格式 | 城市名重复作省位：`"Shanghai, Shanghai"`。格式恒为两段，下游 `split(", ")` 无需分支。 |
| 2b | 分隔符 | `", "`（逗号 + 空格），如 `"Wuxi, Jiangsu"`。（2026-07-14 用户补充确认） |
| 3 | 火车票站名→城市 | 参考 reimbursement-helper `locationMapping` 的思路：城市名最长前缀匹配 + 少量非同名站别名表。不搬全国站名表。 |
| 4 | 实现路线 | 方案 A：纯静态表 + 确定性转换。不引入 pypinyin，不改 OCR prompt（避免缓存全量作废）。 |
| 5 | 表外县级市（昆山/义乌/张家港等） | 输出 `null`，中文原值保留在 `ocr_primary.city`。遇实际 miss 再加补充表（YAGNI）。 |
| 6 | mealType 行为 | 咖啡关键词检测 + 非咖啡随机 `random.choice(["中餐", "晚餐"])`。接受重跑不可复现的代价。 |
| 7 | 咖啡关键词表 | 照搬上游 `backend/agent/utils/classify.py` 的 `COFFEE_KEYWORDS` 全表（8 中文 + 7 英文），`lower()` 子串匹配。前端 location.ts 的 8 词中文表是其子集，以后端表为准。 |

## 组件 1：`scripts/core/location_city.py`（新模块）

2026-07 本地新模块（非上游快照，登记进 `core/__init__.py` 的 Modifications 清单；不预占版本号——版本标签只在发布时更新 SKILL.md 第 1 行）。**不改动 `location.py`**——`extract_city` 与 `record["city"]` 语义保持原样，快照文件零修改。

### 静态表（三张新表 + 复用两张现有表）

1. `CITY_PINYIN: Dict[str, str]` — 中文城市 → 拼音，307 条（实测 `CITY_CODE_MAPPING` 全键集，初稿"约 140 条"为低估），与 `location.py` 的 `CITY_CODE_MAPPING` 同键集。
   来源：反转 reimbursement-helper `extension/src/utils/location.ts` 的 `englishToChinese` 表。
   - 丢弃别名键（Peking/Canton/Tsingtao/Tientsin），一城一拼音。
   - 西安取无撇号的 `Xian`。城市表统一 `^[A-Za-z]+$` 纯 ASCII（省表因 `Nei Mongol` 例外，见下）。
   - **反转结果必须对照 `CITY_CODE_MAPPING` 键集补齐缺口。** 上游表是 拼音→中文 方向的
     dict，拼音撞键的城市对必然只能收录一个。已核验缺口至少 5 城（上游各只收录了每对的前者）：
     泰州/**台州**（Taizhou）、福州/**抚州**（Fuzhou）、伊春/**宜春**（Yichun）、
     玉林/**榆林**（Yulin）、苏州/**宿州**（Suzhou）。我们的 `CITY_PINYIN` 是 中文→拼音
     方向，不同中文键映射到相同拼音值完全合法——这些同拼音对正是 locationCity 必须带省份的
     原因。表完整性测试（见测试计划 #1）强制 `CITY_PINYIN` 与 `CITY_CODE_MAPPING` 键集一致，防再漏。
2. `PROVINCE_PINYIN: Dict[str, str]` — 省码前缀（城市码前两位）→ 省拼音，27 条（22 省 + 5 自治区）。
   如 `"32" → "Jiangsu"`、`"33" → "Zhejiang"`。注意陕西 `"61" → "Shaanxi"` 与山西 `"14" → "Shanxi"` 的拼写区分。
   自治区用官方罗马化（2026-07-14 用户确认）：`"45" → "Guangxi"`、`"54" → "Xizang"`、
   `"65" → "Xinjiang"`、`"15" → "Nei Mongol"`（含空格）、`"64" → "Ningxia"`。
   因 `"Nei Mongol"` 含空格，省位不保证纯 ASCII 单词——下游解析应以 `", "` 分隔符切分，而非按空格。
   直辖市前缀（11/12/31/50）不在此表——由 `to_location_city` 特判为城市名重复。
3. `STATION_TO_CITY: Dict[str, str]` — 非同名站别名，仅 5 条：
   汉口→武汉、武昌→武汉、临平南→杭州、中川机场东→兰州、河东机场→银川。
   （已程序化核对 reimbursement-helper `locationMapping` 全部 129 个站名：前缀匹配 + 这 5 条别名覆盖 129/129，此表相对全表搬运零信息损失。另已验证 `CITY_CODE_MAPPING` 的 307 个城市名之间不存在互为前缀的情况，前缀匹配无歧义风险。）
4. 复用 `location.py` 现有的 `CITY_CODE_MAPPING`（城市→4 位城市码）与 `ENGLISH_TO_CHINESE_CITY`（英文城市名→中文，用于水单 "WUXI" 场景）。

### 函数（两个纯函数）

```
to_location_city(chinese_city: Optional[str]) -> Optional[str]
```

- 入参中文城市名（已去"市"后缀；调用方负责先做英文→中文归一）。
- 查 `CITY_CODE_MAPPING` 得城市码；前两位 ∈ {11,12,31,50} → 直辖市，省位=城市拼音（`"Shanghai, Shanghai"`）；否则查 `PROVINCE_PINYIN` 得省拼音。
- 城市查 `CITY_PINYIN` 得城市拼音。任一环节查不到 → `None`。
- 输出 `f"{city_pinyin}, {province_pinyin}"`，分隔符为逗号 + 空格。
- 歧义消解示例：泰州（3212）→ `"Taizhou, Jiangsu"`；台州（3310）→ `"Taizhou, Zhejiang"`。

```
extract_location_city(ocr: Dict, category: str) -> Optional[str]
```

复刻 `extract_city` 的类别分链，但**无杭州兜底**，全链落空返回 `None`：

- `RIDEHAILING_INVOICE` / `RIDEHAILING_RECEIPT`：只取 LLM `city`（税号是平台注册地，不代表行程城市）。中文城市（行程单"城市"列，prompt 已约定去"市"）直接 `to_location_city`。
- `TRAIN`：`arrivalStation` → 站名解析（先查 `STATION_TO_CITY` 别名，再对 `CITY_CODE_MAPPING` 键做最长前缀匹配：上海虹桥→上海、无锡东→无锡）→ 得中文城市 → `to_location_city`。站名解析失败降级 LLM `city`，再失败 `None`。
- 其他类别（酒店发票/水单、餐饮、话费、出租车、路桥费等）：`vendorTaxId` 城市码（`extract_city_from_tax_id`，复用 location.py）→ LLM `city`（英文如 "WUXI" 先经 `normalize_english_city_name` 转中文；仍为英文则放弃）→ `None`。

无论城市来源是税号、行程单城市列还是水单 LLM 字段，中文城市 →（拼音, 省份）都是同一条 `to_location_city` 确定性查表路径。

## 组件 2：`scripts/core/meal_type.py`（新模块）

```
COFFEE_KEYWORDS = [
    "咖啡", "星巴克", "瑞幸", "茵赫", "提姆", "意百", "咖世家", "库迪",
    "Starbucks", "Luckin", "MANNER", "Peet", "Costa", "Coffee", "coffee",
]

assign_meal_type(vendor_name: Optional[str]) -> str
```

- `vendor_name.lower()` 后对每个关键词 `keyword.lower()` 做子串包含 → 命中返回 `"咖啡"`（确定性分支）。
- 未命中 → `random.choice(["中餐", "晚餐"])`。取值用全称（非上游缩写"中/晚"），对下游更自描述。
- `vendor_name` 为 None/空 → 直接走随机分支。

### 与 v5.3「不要加回」决定的关系

v5.3 从 `core/classify.py` 快照删除 `detect_meal_type` + `COFFEE_KEYWORDS`，动机是**分类层**不该有非确定性。本设计不推翻它：分类仍确定性归 `MEAL`，`core/classify.py` 维持删除状态；随机只发生在 expense_data.json writer 层（产物字段的产品决策，2026-07 用户拍板）。需同步改写两处防误删登记：

- `core/__init__.py` Modifications 清单：classify.py 条目补注"mealType 逻辑以确定分类+writer 层随机的形式在 meal_type.py 恢复"。
- `CLAUDE.md`「Don't re-add during future snapshot sync」条目：改写为"不要加回 classify.py；writer 层 meal_type.py 是刻意的本地新增"。

### 已知并接受的代价

同一批重跑、`--supplemental` 合并重写 expense_data.json 时，非咖啡 MEAL 记录的 mealType 可能变化。测试对随机分支只断言值 ∈ {"中餐", "晚餐"}。

## 组件 3：`expense_data_writer.py` 接线

新字段**只在 writer 生成 group 时现算**（纯函数，输入为 group 内已有的 OCR dict），不在 Step 6 往 record 增设字段。好处：单一计算点、供数与 group 一致、`--supplemental` 合并后重写自动生效、不碰 postprocess 数据流。

### locationCity（所有 group 顶层，与 category/date 平级）

- 酒店对（`_hotel_groups`）：`extract_location_city(inv_ocr, "HOTEL_INVOICE")` 优先（发票税号城市），落空用 `extract_location_city(fol_ocr, "HOTEL_FOLIO")`（水单 LLM city，英文经归一）。
- 网约车对（`_ridehailing_groups`）：`extract_location_city(rec_ocr, "RIDEHAILING_RECEIPT")` 优先（行程单城市列），落空用发票侧。
- 单据类（`_single_doc_groups`，MEAL/TRAIN/TAXI/MOBILE/TOLLS/UNKNOWN）：`extract_location_city(ocr, category)`。
- 全链落空 → JSON `null`。
- **orphans / unparsed 不加此字段**（待修复记录，下游不直接建报销条目）。

### mealType（所有 group 顶层）

- `category == "MEAL"` 的 group：`assign_meal_type(vendor)`，vendor 即该 group 已算出的 `vendor` 字段值（`ocr.vendorName` → `rec.merchant` → `"—"` 链的结果；`"—"` 占位符自然落入随机分支）。
- 其余所有类别（含 HOTEL/RIDEHAILING 配对组）：恒为 `null`。字段在所有 group 上都存在，保持 schema 均匀。

### schema_version

`expense_data_writer.SCHEMA_VERSION = "1.1"`。

## 组件 4：文档

- SKILL.md 中 expense_data.json 的 schema 文档补两个字段说明与取值示例。
- CLAUDE.md、`core/__init__.py` 的防误删登记改写（见组件 2）。
- 版本标签规范不变：不在模块 docstring / 标题加版本后缀。

## 测试计划

`tests/test_location_city.py` + `tests/test_meal_type.py`（新）+ 现有三个文件的 schema 断言更新：

1. **表完整性**：`CITY_CODE_MAPPING` 每个城市 `to_location_city` 均非 None（防拼音表漏项）；`CITY_PINYIN` 全值匹配 `^[A-Za-z]+$`；`PROVINCE_PINYIN` 覆盖 `CITY_CODE_MAPPING` 出现的全部非直辖市省码前缀。
2. **to_location_city**：无锡→`Wuxi, Jiangsu`；上海→`Shanghai, Shanghai`；泰州/台州分省；陕西城市（西安→`Xian, Shaanxi`）vs 山西城市（太原→`Taiyuan, Shanxi`）；自治区罗马化（拉萨→`Lhasa, Xizang`、呼和浩特→`Hohhot, Nei Mongol`）；未知城市（昆山）→None；None/空串→None。
3. **站名解析**：上海虹桥→上海、无锡东→无锡（前缀）；汉口/武昌→武汉（别名）；未知站→None。
4. **extract_location_city 分链**：网约车只信 LLM city 且税号不参与；TRAIN 走 arrivalStation；MEAL/MOBILE 走税号；水单英文 city "WUXI" 归一成功；三链全空返回 None（**不是杭州**）。
5. **meal_type**：中文关键词（星巴克/瑞幸）与英文关键词（Starbucks/MANNER，大小写混排）命中→咖啡；非咖啡→值 ∈ {中餐, 晚餐}；None vendor→值 ∈ {中餐, 晚餐}。
6. **writer**：配对组 locationCity 优先级（酒店发票优先/网约车行程单优先、主侧落空用副侧）；单据组取值；全空→null；MEAL 组 mealType 非空、非 MEAL 组为 null；orphans/unparsed 无这两个字段；`schema_version == "1.1"`。
7. **既有断言更新**：仅 `test_expense_data_writer.py` 三处（28 行 `SCHEMA_VERSION`、62 行、351 行）`"1.0"` → `"1.1"`。（勘误：初稿曾列 `test_postprocess.py:931` 与 `test_agent_contract.py:673`，核对上下文后确认两处都是 missing.json 的断言，**不动**——missing.json 契约保持 v1.0。）

## 明确不做（YAGNI）

- 不引入 pypinyin 等新依赖。
- 不改 OCR prompt / 不新增 LLM 字段（缓存不失效，零额外 LLM 费用）。
- 不搬全国 12306 站名表；不预建县级市补充表。
- 不给 orphans/unparsed 加新字段。
- 不改 `core/location.py` / `core/classify.py` / `core/matching.py` 快照。
- 不在 CSV / 下载报告.md 中输出这两个字段（只进 expense_data.json）。
