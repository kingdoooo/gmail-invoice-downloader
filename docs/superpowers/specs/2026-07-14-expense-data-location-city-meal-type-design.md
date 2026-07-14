# expense_data.json 新增 locationCity 字段设计

- 日期：2026-07-14
- 状态：已与用户逐项确认，待实现
- Schema 影响：expense_data.json `schema_version` 1.0 → 1.1（纯新增字段，minor 语义）。missing.json 的 schema v1.0 是独立契约，不受影响。
- 范围变更（2026-07-14 最终版）：原设计含 mealType 字段，经二次讨论**移出本项目**，逻辑移交后续 Concur 提交 Skill 在建单时计算——见 `docs/handoff/2026-07-14-meal-type-for-concur-skill.md`。本 spec 只保留 locationCity。

## 背景与动机

expense_data.json 是下游（quick-reimbursement-helper Stage C、outlook-invoice-downloader parity）消费的机器可读产物。当前管线在 Step 6 计算过 `extract_city(ocr, category)` 并存入 `record["city"]`，但该值没有任何消费者——不进 expense_data.json、CSV，也不参与匹配。下游要拿城市只能从 `ocr_primary` 原始字段自行推导。

新需求：**locationCity**——group 级城市字段，格式 `"Wuxi, Jiangsu"`（拼音城市 + `", "` + 拼音省份，逗号后带空格）。带省份是为了消除拼音歧义（泰州/台州都是 Taizhou，但分属 Jiangsu/Zhejiang）。

## 已确认的决策（用户逐项拍板）

| # | 决策点 | 结论 |
|---|--------|------|
| 1 | 城市无法可靠确定时 | 输出 `null`。**不**沿用 `extract_city` 的 `DEFAULT_CITY="杭州"` 静默兜底（项目规范把静默兜底列为反模式）。不因此加 remark_flags。 |
| 2 | 直辖市格式 | 城市名重复作省位：`"Shanghai, Shanghai"`。格式恒为两段，下游 `split(", ")` 无需分支。 |
| 2b | 分隔符 | `", "`（逗号 + 空格），如 `"Wuxi, Jiangsu"`。（2026-07-14 用户补充确认） |
| 3 | 火车票站名→城市 | 参考 reimbursement-helper `locationMapping` 的思路：城市名最长前缀匹配 + 少量非同名站别名表。不搬全国站名表。 |
| 4 | 实现路线 | 方案 A：纯静态表 + 确定性转换。不引入 pypinyin，不改 OCR prompt（避免缓存全量作废）。 |
| 5 | 表外县级市（昆山/义乌/张家港等） | 输出 `null`，中文原值保留在 `ocr_primary.city`。遇实际 miss 再加补充表（YAGNI）。 |
| 6 | mealType | **移交 Concur Skill**（2026-07-14 二次讨论推翻原"writer 层随机分配"决定）。理由：expense_data.json 契约 Concur-agnostic；餐别→custom2 GUID 映射本就只能在 Concur 侧；随机分配移到提交瞬间使本仓库产物完全可复现；提交侧可按天做中/晚错开（按单随机做不到）。完整逻辑规格见交接文档。 |
| 7 | locationCity 语义 | **实际消费地（尽力推断），不是销售方注册地**（2026-07-14 Codex review 采纳）。推论：酒店对取值翻转为**水单 city 优先**、发票税号兜底——集中开票场景（如集团总部主体开票）下税号城市是开票主体注册地，与住宿地可能不同；水单 city 才是酒店实际所在地。网约车维持行程城市优先（同一语义）。MEAL 无水单/行程单可用，仍走税号（餐馆法人通常本地注册，已知局限：连锁餐饮集中开票时可能偏差，记录在案不另建机制）。 |
| 8 | 英文城市归一化范围 | `ENGLISH_TO_CHINESE_CITY` 别名表仅 44 城，远小于 307 城全集（Codex review 实测 JIAXING/Nantong 落 null）。新增 `CITY_PINYIN` 的**大小写无关反向索引**兜底：唯一拼音→中文城市；拼音撞键（Taizhou/Fuzhou/Yichun/Yulin/Suzhou）无省份上下文时→ `null`（宁缺毋错；常见大城如苏州仍由别名表先行解析，不受影响）。 |

## 组件 1：`scripts/core/location_city.py`（新模块）

2026-07 本地新模块（非上游快照，登记进 `core/__init__.py` 的 Modifications 清单；不预占版本号——版本标签只在发布时更新 SKILL.md 第 1 行）。**不改动 `location.py`**——`extract_city` 与 `record["city"]` 语义保持原样，快照文件零修改。

### 静态表（三张新表 + 复用现有表）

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
   **站名查表前先归一**（Codex review 采纳）：`strip()` 去首尾空白（含全角空格/换行，Python `str.strip()` 天然覆盖 `　`），再去一个尾部"站"字——OCR 真实输出可能是 `"汉口站"`、`" 武昌 "` 这类变体，129/129 的覆盖率只对 canonical 键成立。
4. `PINYIN_TO_CITY`（派生反向索引，非手写表）— 由 `CITY_PINYIN` 程序化反转：小写拼音 → 中文城市，**只收录拼音唯一的城市**；撞键拼音（taizhou/fuzhou/yichun/yulin/suzhou）刻意不进索引——无省份上下文时猜测比 null 更糟（决策 #8）。查询前对输入做 `strip().lower()` 并去空格与撇号（`"Xi'an"`→`xian`）。
5. 复用 `location.py` 现有的 `CITY_CODE_MAPPING`（城市→4 位城市码）与 `get_llm_city`（内部含 44 城 `ENGLISH_TO_CHINESE_CITY` 别名表 + 去"市"后缀；别名表命中的历史别名如 Peking/Canton 继续由它处理，miss 的英文原样返回，交给上面的反向索引兜底）。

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
- `HOTEL_FOLIO`：只取 LLM `city`（水单上的城市是酒店实际所在地；水单无税号概念）。
- `TRAIN`：`arrivalStation` → 站名归一（strip + 去尾部"站"）→ 站名解析（先查 `STATION_TO_CITY` 别名，再对 `CITY_CODE_MAPPING` 键做最长前缀匹配：上海虹桥→上海、无锡东→无锡）→ 得中文城市 → `to_location_city`。站名解析失败降级 LLM `city`，再失败 `None`。
- 其他类别（酒店发票、餐饮、话费、出租车、路桥费等）：`vendorTaxId` 城市码（`extract_city_from_tax_id`，复用 location.py）→ LLM `city` → `None`。

LLM `city` 的归一路径统一为：`get_llm_city`（44 城别名表 + 去"市"）→ 若结果仍是英文/拼音，再查 `PINYIN_TO_CITY` 反向索引（唯一拼音→中文；撞键→放弃）→ `to_location_city`。无论城市来源是税号、行程单城市列还是水单 LLM 字段，中文城市 →（拼音, 省份）都是同一条 `to_location_city` 确定性查表路径。

## 组件 2：`expense_data_writer.py` 接线

新字段**只在 writer 生成 group 时现算**（纯函数，输入为 group 内已有的 OCR dict），不在 Step 6 往 record 增设字段。好处：单一计算点、供数与 group 一致、`--supplemental` 合并后重写自动生效、不碰 postprocess 数据流。

### locationCity（所有 group 顶层，与 category/date 平级）

字段语义 = **实际消费地**（决策 #7），配对组取值优先级据此统一为"实际发生地一侧优先、开票主体一侧兜底"：

- 酒店对（`_hotel_groups`）：`extract_location_city(fol_ocr, "HOTEL_FOLIO")` 优先（**水单 city = 酒店实际所在地**），落空用 `extract_location_city(inv_ocr, "HOTEL_INVOICE")`（发票税号城市兜底——多数独立酒店法人本地注册时两者一致，集中开票时税号侧可能偏差故仅作兜底）。
- 网约车对（`_ridehailing_groups`）：`extract_location_city(rec_ocr, "RIDEHAILING_RECEIPT")` 优先（行程单城市列 = 行程实际城市），落空用发票侧（发票分链只看 LLM city、不看税号，见分链定义）。
- 单据类（`_single_doc_groups`，MEAL/TRAIN/TAXI/MOBILE/TOLLS/UNKNOWN）：`extract_location_city(ocr, category)`。
- 全链落空 → JSON `null`。
- **orphans / unparsed 不加此字段**（待修复记录，下游不直接建报销条目）。

### schema_version

`expense_data_writer.SCHEMA_VERSION = "1.1"`。

## 组件 3：文档与一致性清扫

- SKILL.md 中 expense_data.json 的 schema 描述行补 locationCity 说明与取值示例（schema v1.0 → v1.1）。
- `core/__init__.py` Modifications 清单登记 location_city.py 新模块。
- CLAUDE.md 的 v5.3「不要加回」条目**不需要改写**（mealType 已移出本项目，classify.py 的删除决定原样维持）。
- **schema 版本字符串一致性清扫**（Codex review 采纳）——运行代码与当前测试中所有宣称 v1.0 的 expense_data 注释必须同步到 v1.1，否则 writer 头部 docstring 说 "1.0 is a stable promise" 而常量是 "1.1" 直接自相矛盾。清单（已逐处核实）：
  - `scripts/expense_data_writer.py:1`（模块 docstring 首行）、`:9`（"stable promise" 句改为 1.1 起算）、`:354`（`write_expense_data_json` docstring）
  - `scripts/download-invoices.py:1461` 与 `:2475`（两处 `# --- Step 9.-1: expense_data.json (machine-readable, schema v1.0) ---` 注释）
  - `tests/test_expense_data_writer.py:1`（文件 docstring）
  - 历史 `docs/plans/` / `docs/brainstorms/` 里的 v1.0 是 lineage，**不动**。
- 版本标签规范不变：不在模块 docstring / 标题加版本后缀。
- mealType 交接文档：`docs/handoff/2026-07-14-meal-type-for-concur-skill.md`（逻辑规格 + 参考实现 + 上游 GUID 映射出处，供后续 Concur Skill 直接采用）。

## 测试计划

`tests/test_location_city.py`（新）+ 现有断言更新：

1. **表完整性**：`CITY_CODE_MAPPING` 每个城市 `to_location_city` 均非 None（端到端 round-trip，防拼音/省份表漏项）；`CITY_PINYIN` 与 `CITY_CODE_MAPPING` 键集双向相等；`CITY_PINYIN` 全值匹配 `^[A-Za-z]+$`；`PROVINCE_PINYIN` 覆盖 `CITY_CODE_MAPPING` 出现的全部非直辖市省码前缀。
2. **表内容正确性抽查**（Codex review #9 部分采纳）：完整性测试查不出"嘉兴→Nantong"这类错误映射，按省抽样断言具体值——每省至少省会 + 1 个非省会城市（约 60 条显式断言），并覆盖全部 5 组同拼音城市对。307 条全量断言无意义（等于把表抄进测试），生成校验脚本超出本次范围（表一次成型后是只读静态数据）。
3. **to_location_city**：无锡→`Wuxi, Jiangsu`；上海→`Shanghai, Shanghai`；泰州/台州分省；陕西城市（西安→`Xian, Shaanxi`）vs 山西城市（太原→`Taiyuan, Shanxi`）；自治区罗马化（拉萨→`Lhasa, Xizang`、呼和浩特→`Hohhot, Nei Mongol`）；未知城市（昆山）→None；None/空串→None。
4. **站名解析**：上海虹桥→上海、无锡东→无锡（前缀）；汉口/武昌→武汉（别名）；**归一变体：`"汉口站"`、`" 武昌 "`、`"　上海虹桥　"`（全角空格）均解析成功**（Codex review #5 采纳）；未知站→None。
5. **英文城市反向索引**（Codex review #1 采纳）：`"JIAXING"`→`Jiaxing, Zhejiang`、`"Nantong"`→`Nantong, Jiangsu`（别名表外、反向索引命中）；`"WUXI"`→`Wuxi, Jiangsu`（别名表命中，路径不变）；`"Taizhou"`→None（撞键拼音、无省份上下文，宁缺毋错）；`"Kunshan"`→None（表外县级市）。
6. **extract_location_city 分链**：网约车只信 LLM city 且税号不参与；HOTEL_FOLIO 只信 LLM city；TRAIN 走 arrivalStation；MEAL/MOBILE 走税号；三链全空返回 None（**不是杭州**）。
7. **writer**：配对组 locationCity 优先级（**酒店水单优先**/网约车行程单优先、主侧落空用副侧兜底）；单据组取值；全空→null；orphans **与 unparsed 都要实际构造并断言**无此字段（Codex review #7 采纳——原计划测试名含 unparsed 但没构造 unparsed 记录；构造方式：`category="UNPARSED", ocr=None` 的 record 会进 `matching_result["unparsed"]`，已实测验证）；`schema_version == "1.1"`。
8. **既有断言更新**：仅 `test_expense_data_writer.py` 三处（28 行 `SCHEMA_VERSION`、62 行、351 行）`"1.0"` → `"1.1"`。（勘误：初稿曾列 `test_postprocess.py:931` 与 `test_agent_contract.py:673`，核对上下文后确认两处都是 missing.json 的断言，**不动**——missing.json 契约保持 v1.0。）

## 明确不做（YAGNI）

- **不做 mealType**——移交 Concur Skill（见范围变更与交接文档）。
- 不引入 pypinyin 等新依赖。
- 不改 OCR prompt / 不新增 LLM 字段（缓存不失效，零额外 LLM 费用）。
- 不搬全国 12306 站名表；不预建县级市补充表。
- 不给 orphans/unparsed 加新字段。
- 不改 `core/location.py` / `core/classify.py` / `core/matching.py` 快照。
- 不在 CSV / 下载报告.md 中输出该字段（只进 expense_data.json）。
