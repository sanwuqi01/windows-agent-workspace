# 代码动效视觉规范（交接给 Codex 实施）

> 目的：把「每次让模型即兴做美术」改成「按固定设计系统填空」。本文件 = 已实测通过的规范 + 可直接粘贴的改动清单。
> 证据来源：2026-11-27 用 02 期《试管医保能报吗》、01 期《反复流产要查男方》真实口播产出的两批镜头。
> 交付产物：`F:\agent\广济医疗-医生IP-代码动效\2026.11.27 刘艳香\`（6 条 MP4 + 源码 HTML + 对齐表）。

---

## 一、要解决的问题（改之前长什么样）

`plan.py` 原样直出（`medical-motion\outputs\20261127-yibao\code-01`、`code-02`，见 `对比_原样两镜+改版.mp4`）的 5 个硬伤，**全部是设计规格缺失导致，不是文案问题**：

| # | 现象 | 根因 |
|---|---|---|
| 1 | 内容只占 1080×1920 上 60%，中间 400–700px 全空 | prompt 只给了画幅，没给安全区、没给栅格 |
| 2 | 正文 23–40px，手机上不可读 | 没有字号下限；标题与正文只差一档 |
| 3 | 末帧 6 个胶囊互相压；胶囊落进分区标签里；字幕贴分区底边 | brief 里写死了元素数量与堆叠方式，模型自己算坐标 |
| 4 | 平色块 + 一条虚线，像 PPT 示意图 | 没有色板、没有层级、没有卡片/描边/阴影规则 |
| 5 | 动效只有 translate + fade，节奏平 | 没有入场序列与时长规范 |

而 `visual_brief` 由模型自由书写（例：「深青近黑渐变底、6 个灰色胶囊自下而上」），等于每条镜头都重新做一次视觉决策 —— 这是不稳定的根源。

**结论**：把视觉决策从「每条镜头即兴」上提到「项目级设计系统」，prompt 只负责「按规范填内容」。

---

## 二、渲染契约（不可改动，改了 render.mjs 直接失败）

```html
<div id="stage"
     data-composition-id="shotId"      <!-- 与 window.__timelines 的键名完全一致 -->
     data-start="0"
     data-duration="6"                  <!-- 整数秒，必须等于 CLI 传入的 seconds -->
     data-width="1080" data-height="1920" data-fps="30">
```

- 单文件 HTML，图形/样式/时间线全部内联；唯一外部资源是 `<script src="assets/gsap.min.js"></script>`
- `const tl = gsap.timeline({ paused: true }); window.__timelines = { shotId: tl };`
- 字体只写 `font-family: "Microsoft YaHei", sans-serif`，**不要自己写 `@font-face`**（`generate.py` 会注入两条 local 声明，HyperFrames 会逐个校验字体名）
- 时间线最后一拍固定：`.to({}, { duration: 0.01 }, <duration - 0.01>)`，否则时间线短于 data-duration

### 2.1 动效属性限制（踩过的坑，必须写进 prompt）

HyperFrames `--strict` 的 lint 只允许 **transform（x/y/scale/rotate）、opacity、颜色类（backgroundColor/borderColor/boxShadow）、strokeDashoffset**。

实测报错（本次真实触发，渲染被中止）：

```
✗ Aborting render due to lint issues in --strict mode: 1 error(s)
  gsap_non_transform_motion: GSAP tween on "#foot" uses motion that snaps to
  integer device pixels: letterSpacing.
  Fix: do not animate letterSpacing (they reflow text and snap glyph positions)...
```

**禁止 tween**：`letterSpacing / fontSize / width / height / top / left / margin / padding / borderRadius`。
**替代**：拉长/划线用 `scaleX` + `transform-origin: left center`；出现用 `from({opacity:0, x/y})`。

---

## 三、设计令牌（Design Tokens）

### 3.1 画布与安全区

| 项 | 值 | 说明 |
|---|---|---|
| 画布 | 1080×1920 | 竖版 9:16 |
| 左右安全边 | 96px | 内容宽固定 **888px**（96 → 984） |
| 内容顶起 | 196px | eyebrow 基线 |
| 内容底边 | ≤ 1450px | **1450–1920 是字幕 + 重点词安全区，不许放内容**；只允许一层底部辉光 |
| 条目最小间距 | 40px | 卡片间距 154–206 |

> 这条直接解决「内容挤在下半屏被字幕压住」和「元素重叠」：**所有元素都有确定的 y 区间**。

### 3.2 字号（只允许这几档，不许出现 23/30/36 这种中间值）

| 档 | 值 | 用途 |
|---|---|---|
| D1 | 104px / 700 / 字距 6px | 主标题（2–6 字） |
| D2 | 92–100px / 700 / 字距 8px | 次大标题、结论半句 |
| D3 | 76–78px / 700 / 字距 4–5px | 结论脚注、列表条目（纯排版式） |
| D4 | 62px / 400 / 字距 3px | 卡片正文、条件句 |
| D5 | 56–58px / 400 / 字距 3px | 卡片内次级行 |
| D6 | 44–46px / 400 / 字距 2px | 胶囊 chip、辅助小字 |

**换行要人工断**：一行 ≤ 9 个全角字。`62px × 12 字`（744 + 字距）就超过 888-92 的内宽，会掉成「全部都能 / 报」这种断字；`82px × 9 字` 同理。要么降档，要么用 `<br>` 在语义边界断。

### 3.3 色板（5 色，全片统一）

| 名称 | 值 | 用途 |
|---|---|---|
| bg 底 | `radial-gradient(140% 78% at 50% 0%, #123c42 0%, #0a2328 44%, #061418 100%)` | 全屏底 |
| 底部辉光 | `radial-gradient(70% 44% at 50% 96%, rgba(88,224,196,0.14), transparent 70%)` | `::after`，`pointer-events:none` |
| ink 主文字 | `#FFFFFF` / `#F3FBF9` | 标题、条目 |
| muted 次要 | `#B9D6D2`（条件句、次级）/ `#7FA9A4`（辅助） | |
| mint 强调 | `#58E0C4` | **全片唯一强调色**：结论、勾选、eyebrow、箭头 |
| warn 否定 | `#FF8F7A` | **只用于否定/排除**（✕、划线），不做装饰 |

卡片：`background: linear-gradient(180deg, rgba(24,66,70,.92), rgba(14,42,46,.92))`；`border:1px solid rgba(112,196,184,.26~.34)`；`box-shadow: 0 24px 60px rgba(0,0,0,.34), inset 0 1px 0 rgba(255,255,255,.07)`；圆角 30–34px。
面板（清单容器）：`background: rgba(9,30,34,.86~.9)`，同上描边/阴影，圆角 34px。
分隔线：`height:1px` + `linear-gradient(90deg, transparent, rgba(126,196,186,.42), transparent)`，**出现在标题与内容之间、内容与脚注之间各一次**。

---

## 四、组件库（prompt 里直接给这些片段，模型只填内容）

参照实现：`medical-motion\examples\shot-design-system.html`（**已 Render 通过，作为唯一 few-shot 样例**）。

1. **eyebrow** 96×8px，圆角 4，mint，`from({scaleX:0, transformOrigin:"left center"})`
2. **主标题** D1 白字，`from({opacity:0, y:44})`
3. **条目行 · 卡片式**（有图标时）：888×176，`display:flex; align-items:center; padding-left:44px`，左 48–56px 描边图标 + D4/D5 文字
4. **条目行 · 纯排版式**（字少时优先，避免卡片右半空）：888 宽；上方 1px rule（`scaleX 0→1`）+ 18px mint 圆点 + D3 文字 76px
5. **条目行 · 勾选式**：56px 勾选框（`border:3px solid rgba(150,206,196,.5); border-radius:15px`）+ D3 文字；勾选后 `borderColor → #58E0C4`
6. **勾 SVG**：`viewBox="0 0 40 32"`、`pathLength="1"`、CSS `stroke-dasharray:1`；GSAP `fromTo(path,{strokeDashoffset:1},{strokeDashoffset:0, duration:.34})`
7. **胶囊 chip**：高 84–96，`padding:0 34–38`，圆角 = 高/2，`font-size 42–46`
8. **结论脚注**：D3 mint + 上方 hairline，`from({opacity:0, y:30})`
9. **否定标记**：✕ = 82px 圆（`circle fill rgba(255,143,122,.10) stroke #FF8F7A`）+ 两条 5.4px 描边线；划线 = `height:10px; background:#FF8F7A`，`scaleX 0→1`，`transform-origin:left center`

---

## 五、动效节奏（固定，不即兴）

| 段 | 起始 | 时长 | ease |
|---|---|---|---|
| eyebrow | 0 | 0.45 | power3.out |
| 主标题 | 0.12–0.15 | 0.60 | power3.out |
| 次级说明 | 0.42–0.45 | 0.50 | power3.out |
| 容器/面板 | 0.90–0.95 | 0.50 | power3.out（scale 0.97→1） |
| 条目 i | 0.95 + i×0.42~0.86 | 0.42–0.52 | power3.out |
| 条目内描边 | 条目 +0.20~0.26 | 0.32–0.36 | power2.inOut |
| 勾选框变色 | 同上 | 0.30 | — |
| hairline | 末条目后 +0.45 | 0.50 | power3.out |
| 结论脚注 | hairline +0.25 | 0.50–0.60 | power3.out |
| 补时 | duration-0.01 | 0.01 | — |

信息拍上限：**6s 片 ≤ 3 拍；7s 片 ≤ 4 拍**。拍与拍之间靠 hairline 或脚注切换，不靠元素乱飞。

---

## 六、内容硬约束（写进 prompt，作为禁止项）

1. 屏幕文字**只能取自对应原文**；不得新增数字、比例、金额、报销范围、结论、口号。
2. **限定词必须原样保留**：才可能 / 可能 / 部分 / 都 / 不一定 / 建议 / 需要。
3. 一行 ≤ 9 全角字；换行由 `visual_brief` 指定断点，禁止让浏览器自动 wrap 断字。
4. 不用 emoji、不用图标字体、不引入任何外链（图片/字体/CDN）。
5. **一条镜头只讲一件事**：一组并列（2–4 项）、一个条件链、或一个否定结论。
6. 屏幕文字总量 ≤ 12 个词块；超过说明这条不适合代码动效。

### 选镜判据（给 `plan.py` 的 `worker_plan`）

- **可做**：并列列举（2–4 项）、条件/因果（A 才 → B）、前后对比、步骤流程、否定结论、原文自带的数量结构。
- **不做**：纯铺垫/悬念句、自我介绍、落点号召、合规收束句、与已有空镜同义的句子、短于 3s 的段、抽象泛谈。

---

## 七、给 Codex 的改动清单

### 7.1 `generate.py`：替换 prompt（核心改动）

现 prompt 只有 2 条要求（只输出 HTML + 文件契约），改为下面这版（可直接替换 `generate_html()` 里的 `prompt = f"""..."""`）：

```python
prompt = f"""根据以下医疗科普口播，编写一个竖屏无声插入镜头。只输出完整 HTML，不要解释。

【必须遵守的渲染契约】
- 1080×1920，30fps，时长 {seconds} 秒，整数秒。
- 根节点一个：data-composition-id / data-start="0" / data-duration="{seconds}" / data-width="1080" / data-height="1920" / data-fps="30"。
- window.__timelines = {{ <与 data-composition-id 同名>: paused 的 gsap.timeline }}。
- 只引用 assets/gsap.min.js；CSS 字体统一 "Microsoft YaHei", sans-serif，不要自己写 @font-face。
- 所有样式、图形、时间线内联；不访问网络、不生成配音或媒体。
- 只允许 tween：transform(x/y/scale/rotate)、opacity、backgroundColor、borderColor、boxShadow、strokeDashoffset。
  绝对禁止 tween：letterSpacing、fontSize、width、height、top、left、margin、padding、borderRadius（HyperFrames --strict 会中止渲染）。
- 时间线最后一拍：.to({{}}, {{ duration: 0.01 }}, {seconds - 0.01})。

【必须遵守的视觉规范】
- 左右安全边 96px，内容宽 888px；内容顶起 196px；内容底边不超过 1450px（1450 以下留给字幕，禁止放内容）。
- 字号只用这几档：104 / 92 / 76 / 62 / 56 / 46（px）。不得出现 23/30/36 等中间值，正文不得小于 46px。
- 一行不超过 9 个全角字；需要换行时在语义边界用 <br>，不要让浏览器自动折行。
- 底色：radial-gradient(140% 78% at 50% 0%, #123c42 0%, #0a2328 44%, #061418 100%)；
  另加一层底部辉光 radial-gradient(70% 44% at 50% 96%, rgba(88,224,196,0.14), transparent 70%)。
- 唯一强调色 #58E0C4（mint）；否定/排除才用 #FF8F7A；其余白 #F3FBF9 与次要 #B9D6D2。
- 卡片：linear-gradient(180deg, rgba(24,66,70,.92), rgba(14,42,46,.92))，1px rgba(112,196,184,.3) 描边，
  0 24px 60px rgba(0,0,0,.34) + inset 0 1px 0 rgba(255,255,255,.07)，圆角 30–34px。
- 条目字少（≤4 字）时用纯排版式条目行（888 宽 + 上方 1px 分隔线 + 18px 圆点 + 大字），不要撑成空卡片。
- 标题与内容之间、内容与结论之间各放一条 1px 渐变分隔线。
- 动效节奏：eyebrow 0s/0.45s → 标题 0.12s/0.6s → 主体 0.95s 起逐项 stagger 0.42–0.86s（单项 0.42–0.52s）
  → 分隔线 0.5s → 结论 0.5–0.6s；全片不超过 3–4 个信息拍。ease 用 power3.out，描边用 power2.inOut。

【内容约束】
- 屏幕文字只能取自下面的原文；不得新增数字、比例、金额、范围、结论。
- 必须保留限定词：才可能 / 可能 / 部分 / 都 / 不一定 / 建议 / 需要。
- 一条镜头只讲一件事（一组并列、一条条件链、或一个否定结论）。
{f'本镜头已定信息结构：{visual_brief}' if visual_brief else ''}
可参考的样例文件（结构与写法照它，内容和时间线必须按本次原文重做）：
{example}

待表现的口播原文：
{source}
"""
```

同时把 `example` 指向新样例：

```python
example = (MODULE / "examples" / "shot-design-system.html").read_text(encoding="utf-8")
```

### 7.2 `plan.py`：`worker_plan` 的 brief 要求改为「只写信息关系」

删掉允许美术描述的部分，改为：

> `visual_brief` 只写**信息结构**，不要写美术：不写颜色、底色、材质、光影、镜头语言、元素具体数量与坐标、动效轨迹。请写成「先出现什么关系 → 再出现什么关系 → 落到哪句结论」，外加每条屏幕文字必须取自的原文片段与断行位置。视觉一律由项目设计规范决定。

并在 `validate_plan` 增加两条校验（低成本、挡住明显跑偏）：

```python
if re.search(r'深青|渐变底|胶囊|微光|描边动画|悬浮|发光|色调|摄影|镜头|体积光|景深', brief):
    raise ValueError(f"代码镜头 {index} 的 visual_brief 写了美术描述，应只写信息结构")
```

（关键词表可按实际扩充。）

### 7.3 新增 `examples/shot-design-system.html`（已随本文件提交）

Render 验证过的规范样例（"就诊前三件事"），保留它作为唯一 few-shot；`examples/visit-notes.html` 保留但不再被 prompt 引用。

### 7.4 可选但建议：渲染前版式质检 `qa_layout.mjs`

用 HyperFrames 同一套浏览器（`render.mjs` 里 `state.appRoot`）加载 HTML、在 `t = 0.6×dur` 与 `t = dur-0.5` 两个时刻截图，断言：

1. 所有可见文字元素 `getComputedStyle().fontSize ≥ 44px`
2. 所有元素 `getBoundingClientRect()` 在 `x∈[96,984]`、`y∈[196,1450]` 内（背景层除外）
3. 任意两个 `[data-item]` 元素的 rect 相交面积 ≤ 20%
4. 文本元素 `scrollWidth <= clientWidth + 1`（挡住折行断字）

不通过就带着失败原因重生成一次（`generate_html` 再跑），仍失败则中止。这一层能挡掉本次返工过的全部 3 类问题（折行、重叠、出界）。

### 7.5 建议同时把「已交付物」登记成回归基准

`F:\agent\广济医疗-医生IP-代码动效\2026.11.27 刘艳香\源码\*.html` 六份是真实验收过的结构，可作为 golden samples：新规范改了以后，用它重渲并对帧比对，防止规范漂移。

---

## 八、已知坑（本次实际踩到，写进注释避免重犯）

| 坑 | 症状 | 处理 |
|---|---|---|
| tween `letterSpacing` | `gsap_non_transform_motion` 直接中止渲染 | 只用 scaleX 拉伸，或把字距写死在 CSS |
| 62px × 12 全角字 | 掉成「全部都能 / 报」 | 降档到 60 或 `<br>` 语义断行 |
| 82px × 9 全角字 | 掉成「完整的男方备孕筛 / 查」 | 降到 70px |
| 888 宽卡片放 4 个字 | 右半屏空、像没做完 | 改纯排版式条目行 |
| 面板 560 高放 3 行 96 | 行挤在上半、下半空 | 面板高 = 行数×行高 + padding，或 `justify-content: space-between` 且行高 ≥104 |
| 文字与内容都堆在上 60% | 构图头重 | 主内容区 y 从 470 起、结论落在 1140–1340 |

---

## 九、验收清单（每批交付前）

- [ ] `render.cmd` 一次通过，无 lint 报错
- [ ] `ffprobe`：1080×1920 / 30fps / duration 等于 data-duration
- [ ] 抽帧 1fps 拼图自查：无重叠、无出界、无自动折行断字、无空卡
- [ ] 屏幕文字逐条与原文比对，限定词齐全，无新增数字
- [ ] 与本期已有空镜无同义重复
- [ ] 对齐表写了：期 / 段 / 合并草稿时码 / 建议插入时长 / 屏幕文字
