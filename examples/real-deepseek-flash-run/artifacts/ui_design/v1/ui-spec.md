# DeskFlow UI 设计规范（UI Spec 1.0）

契约源：`requirements/requirements.json`、`product/contracts.md` §3。令牌结构化版本见 `design-system.json`，线框见 `wireframe.html`。实现约束：纯原生 HTML/CSS/JS，仅 `app/static/index.html|styles.css|app.js`，无 CDN、无外链字体。

## 1. 设计概念与品牌气质

**概念：「工牌 + 信号灯」**。DeskFlow 是员工每天要面对的内部工具，而不是营销页面，因此走**冷静的工务感**：暖纸白底、深松绿主色、单一铜橙强调色，页面像一张排得整齐的工单纸，靠分隔线、留白与字重建立层级，而不是靠大面积色块和渐变。**全站不使用紫色渐变、玻璃拟态、投影堆叠**。

**信号灯语义**：只有 SLA 风险使用高饱和色（临近=琥珀、超期=红），其余一切颜色都是中性或品牌色。这样"哪里真的着急"在整屏里一眼可见；同时所有状态/优先级/风险都带中文文字或符号（▲ 超期 / ● 临近 / ○ 正常），满足 NFR-005「不得只靠颜色区分」。

气质关键词：克制、可读、直白、不谄媚。禁止装饰性插画、大圆角胶囊、图标字体。

## 2. 颜色令牌

| 令牌 | 值 | 用途 |
| --- | --- | --- |
| brand | #0B5D52 | 主导航背景、主按钮、当前页指示、焦点环 |
| brandDark | #073F38 | 主按钮 hover/active、导航选中态 |
| brandSoft | #E4F0EC | 主按钮次要态、选中行底、标签浅底 |
| accent | #B4600F | 链接、下钻入口、次要强调（不与 danger 混用） |
| canvas | #F4F5F3 | 页面背景（略偏暖灰，非纯白） |
| surface | #FFFFFF | 卡片、表格、表单容器 |
| surfaceAlt | #FAFBF9 | 表头、条纹行、注释区 |
| ink | #17212B | 正文与标题（对比度 ≥ 12:1 on surface） |
| inkSoft | #3C4B58 | 次要正文、表单说明 |
| muted | #5C6B77 | 时间戳、元信息、占位符（对比度 ≥ 5.6:1） |
| border | #D7DEE2 | 卡片/表格分隔线（1px） |
| borderStrong | #B9C4CB | 输入框边框（3:1 以上对比） |
| success | #1D6B3F | 已解决/正常风险文字与符号 |
| successSoft | #E6F2EB | 已解决底色 |
| warning | #8A5A0B | SLA 临近文字（底色 #FBF1DF） |
| danger | #A4231C | SLA 超期、只读破坏性提示（底色 #FBEAE8） |
| focus | #B4600F | 焦点环（2px 实线 + 2px 偏移） |

规则：文字对比度一律 ≥ 4.5:1；`warning/danger` 只用于文字与 4px 左侧色条，不做整行底色填充（保持低饱和）。状态徽标用「浅底 + 深字 + 1px 边」，不可只用色块。

## 3. 字体与字号

字体栈（系统字体，零外链）：`system-ui, -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif`；工单号与时间用等宽：`ui-monospace, "SFMono-Regular", Consolas, "Liberation Mono", monospace`。

| 角色 | 字号 / 行高 | 字重 |
| --- | --- | --- |
| 页面标题 H1 | 22px / 30px | 700 |
| 区块标题 H2 | 16px / 24px | 700 |
| 正文 | 14px / 22px | 400 |
| 辅助说明 | 13px / 20px | 400 |
| 徽标/表格表头 | 12px / 16px | 600，字距 0.02em |
| 指标数字 | 30px / 36px，等宽 | 700 |

不使用 400 以下的细字重；正文不使用 `font-weight: 300`。

## 4. 间距、圆角、阴影、动效

- 间距（4 的倍数）：4 / 8 / 12 / 16 / 20 / 24 / 32 / 48。页面容器最大宽 1180px，左右内边距桌面 24px、窄屏 16px；卡片内边距 16px（窄屏 12px）。
- 圆角：`sm 4px`（徽标、输入框）、`md 8px`（按钮、卡片）、`lg 12px`（浮层）；徽标不做全圆胶囊。
- 阴影：`xs 0 1px 2px rgba(23,33,43,.06)`（卡片）、`md 0 6px 18px rgba(23,33,43,.10)`（下拉/浮层）、`lg 0 18px 48px rgba(23,33,43,.22)`（模态遮罩层）。表格行 hover 不加阴影，只换底色 `surfaceAlt`。
- 动效：`fast 120ms`（hover/focus 颜色）、`base 180ms`（浮层淡入 + 4px 上移）、`slow 240ms`（模态）。缓动 `cubic-bezier(.2,.6,.3,1)`。禁止循环动画与位移动画超过 8px。`@media (prefers-reduced-motion: reduce)` 下全部动画时长归零、无 transform。

## 5. 页面信息架构与布局

全站三段式：顶部 `#nav`（品牌名 DeskFlow + 角色显示名 + 注销）→ 主容器（页头标题 + 内容）→ 底部注释（免责/演示提示）。窄屏导航折为两行（品牌行 + 可横向滚动的标签行，标签行自身 `overflow-x:auto`，`body` 不出现横向滚动）。

### 5.1 登录页 `#/login`
- 布局：居中单列卡片（宽 400px，窄屏 100%）。卡片上方品牌区（DeskFlow + 副标题「内部 IT 服务台」）。
- 内容：`#login-form`（用户名、口令 + 主按钮「登录」）、`#login-error`（role=alert 内联错误）、分隔线、`#demo-accounts` 演示账号区（列表：显示名 / 角色中文 / 用户名 / 口令 / 一句用途，底部提示「仅供内部演示，点击可直接填入」）。
- 状态：loading（按钮文案「登录中…」+ disabled）；错误（401 显示「用户名或口令不正确，请重试」，不清空用户名）；成功（toast + 跳角色首页）。
- 交互：Enter 提交；演示账号行可用键盘 Enter 填入；不得在 localStorage 保存口令。

### 5.2 我的工单 `#/my-tickets`（列表）
- 页头：H1「我的工单」+ 右侧主按钮「新建工单」+ 计数 `#list-count`（显示「共 N 条」，取 `total`）。
- 筛选区 `#filters`：搜索框 `#filter-q`（placeholder「搜索标题、描述或工单号」）、状态 `#filter-status`（默认「未关闭」，选项：未关闭/新建/处理中/已解决/已关闭）、分类 `#filter-category`、优先级 `#filter-priority`、排序 `#sort-select`（默认「最近更新」）。筛选控件桌面一行（grid 4 列换行），窄屏堆叠为一列；「清空筛选」文字按钮。
- 列表 `#ticket-list`：桌面为表格（工单号/标题/分类/优先级/状态/SLA/更新时间/操作），`<li class="ticket-row" data-code>`；窄屏 ≤640px 表头隐藏、每行折为卡片（每格前用 `data-label` 展示字段名，如「状态」）。整行可点进入详情（`data-action="open-ticket"`）。
- 状态：`data-state="loading"` 显示 3 条骨架行 +「加载中…」；`empty` 用 `#ticket-empty`：「当前筛选条件下没有匹配的工单，可调整筛选或清空搜索词」+「新建工单」按钮；`error` 用 `#error-banner` 显示接口中文 `message` +「重试」按钮。
- 分页 `#pagination`：`#page-prev` / `#page-info`（「第 1 / 3 页 · 共 45 条」）/ `#page-next`；边界禁用并保持可见。

### 5.3 新建工单 `#/tickets/new`（新建）
- 布局：单列表单卡片（最大宽 720px），页头 H1「新建工单」+ 说明「填写 4 项即可提交，提交后可在『我的工单』跟进」。
- 字段：标题 `#ticket-title`（≤120，必填，右侧字数计数「12 / 120」）、分类 `#ticket-category`（6 项枚举，首项为占位「请选择分类」）、优先级 `#ticket-priority`（默认「中」，4 项，附 SLA 提示「中：8 小时内首次响应 / 48 小时内解决」）、描述 `#ticket-description`（textarea ≥10 字符，附提示「请描述现象、影响范围和已尝试的步骤，至少 10 个字符」）。
- 校验：失焦与提交时做与契约 §2.3 一致的长度校验，错误就地显示在字段下方（`aria-describedby` 指向错误节点）并置 `aria-invalid="true"`；服务端 400 时把 `error.fields` 逐字段写入对应错误节点 + `#ticket-form-error`（`aria-live="assertive"`），**不创建工单**、保留已填内容。
- 提交：按钮 `#ticket-submit`，loading 文案「提交中…」；成功跳 `#/tickets/{code}` 并 toast「工单已提交，工单号 DF-000012」。次按钮「取消」返回上一页（默认 `#/my-tickets`）。

### 5.4 工单详情 `#/tickets/{code}`（详情，三方共享）
- 布局：桌面两栏（主栏 2/3：详情卡 + 活动历史 + 评论区；侧栏 1/3：操作面板 + SLA 面板）；窄屏单列，操作面板上移至详情卡之后（可折叠区保持展开）。
- 详情卡 `#ticket-detail`：`#detail-code`（等宽，可复制感）、标题（H1 级）、`#detail-status` / `#detail-priority` 徽标、`#detail-assignee`（受理人显示名或「未受理」）、提交人与创建时间（本地化时间）、分类、完整描述（保留换行 `white-space: pre-wrap`、break-word）。
- SLA 面板 `#detail-sla`：三条读数——首次响应期限、解决期限（本地化时间）、当前风险（○ 正常 / ● 临近 / ▲ 超期，并给出「剩余 2 小时 15 分」或「已超期 3 小时 40 分」）；resolved/closed 时显示「已解决/已关闭，不再计算 SLA 时限」，不要显示空白或 0。
- 操作面板（按角色与状态渲染，不渲染即不可点）：`#action-claim`（new→受理）、`#action-priority`（4 项芯片选择，选中即提交）、`#action-assign`（下拉：agent/manager 用户 + 「未指派」）、`#action-resolve`（展开内联表单：解决说明 ≥5 字符 → 提交）、`#action-close`（仅提交人且 resolved、「确认已解决」）、`#action-reopen`（仅提交人且 resolved、「仍有问题，重开」+ 原因 ≥5 字符）。`closed` 状态隐藏全部写操作并在详情卡显示「该工单已关闭，仅可查看」。
- 活动历史 `#event-list`：时间升序倒排（最新在上并标注「最新」），每条 = 时间 + 操作人 + 动作中文（创建/受理/优先级变更 高→紧急/指派给 XX/已解决/已关闭/已重开/评论）。内部可见事件加「内部」徽标与左侧虚线，仅 agent/manager 可见。
- 评论区 `#comment-list` + `#comment-form`：`#comment-body`（≥1 字符）、`#comment-internal` 复选框（仅 agent/manager 渲染，标签「内部备注（员工不可见）」）、`#comment-submit`、`#comment-error`。内部备注卡片用 `surfaceAlt` 底 + 左侧 3px 虚线 + 「内部备注」徽标；公开评论正常 surface 底。`closed` 时未关闭评论输入并提示「工单已关闭，无法继续评论」。
- 错误态：403 用 `#forbidden` 区块显示「无权访问该工单，它可能属于其他同事」+「返回我的工单」；404 显示「工单 DF-000999 不存在或已被删除」；错误信息不得回显任何工单内容。
- 成功态：任何操作成功后用返回的 ticket 就地更新徽标/SLA/操作面板，再刷新事件与评论，toast 一句结果（如「已受理，状态更新为处理中」）；409 时 toast 使用接口中文 `message`（如「该工单已被 li.wei 受理」）并刷新详情。

### 5.5 支持工作台 `#/workbench`（列表，agent/manager）
- 与「我的工单」共用同一列表组件，差异：筛选区多出 `#filter-assignee`（全部/我受理的/未指派/具体受理人）与 `#filter-sla`（全部/临近超期/已超期）；默认状态「未关闭」、默认排序「优先级+创建时间」；行内操作按钮：受理（`data-action="claim"`，仅 new 且无受理人）、改优先级（`data-action="priority"`）、指派（`data-action="assign"`）、查看（`data-action="open-ticket"`）。
- 支持 hash 查询串驱动筛选（`#/workbench?status=open&priority=high&sla=near`）：进入页面时读取并回填控件，改筛选即更新 hash（`history.replaceState` 或直接赋值 `location.hash`，禁止刷新）。
- 顶部一行「当前口径」提示：`未关闭 = 状态不等于已关闭`，并显示 `#list-count`。
- 角色限制：employee 直接访问时渲染 `#forbidden`「该页面仅支持团队与负责人可用」+ 返回「我的工单」链接，不渲染任何操作入口、不循环重定向。

### 5.6 概览仪表盘 `#/overview`（总览，manager）
- 页头：H1「服务台概览」+ 右侧「时间窗」选择（近 7/14/30 天，影响趋势图与 `days` 参数）+ 刷新按钮。
- `#overview-cards`：卡片栅格（桌面 4 列 → 平板 2 列 → 窄屏 1 列）。每张卡片 = 指标名（12px muted）+ 大数字（30px 等宽）+ 一句口径说明 + 可点下钻（整卡为 `<a data-metric="..." data-drill="#/workbench?...">`，hover 底色 `brandSoft`，右下角「查看明细 →」）。卡片集合：未关闭总数 `open_total`、已关闭总数 `closed_total`、按状态（新建/处理中/已解决 三键，`by_status.*`）、按优先级（4 键，`by_priority.*`）、按分类（6 键，`by_category.*`）、SLA 已超期 `sla_breached`、SLA 临近 `sla_near`、平均解决耗时（含「样本 N 张」与「样本为 0 时显示 —」）。
- 下钻规则：所有卡片都跳到 `#/workbench?` + 与接口一致的查询串；`sla_breached|near` 卡片附带 `status=open`；`closed_total` 卡片跳 `status=closed`。下钻后工作台 `#list-count` 必须与卡片数字相等（AC-016）。
- `#overview-daily`：近 N 天「新建 / 已解决」双色柱状（纯 CSS 高度百分比实现，无图表库），横轴日期、无数据日显示 0 与极浅柱；下方说明「按 UTC 日期统计」。
- 状态：loading 骨架卡片；error 中文错误 + 重试；空数据（无工单）显示「暂无工单数据，员工提交工单后这里会显示队列概况」并保留卡片结构显示 0。
- employee/agent 访问显示 `#forbidden`「仅负责人可查看概览」。

## 6. 浮层与全局反馈

- **确认浮层（dialog）**：用于「确认已解决」「重开」「受理他人已受理工单」等不可逆或易误触操作。居中卡片宽 440px，`role="dialog" aria-modal="true" aria-labelledby`，遮罩 `rgba(23,33,43,.45)`，进入时焦点移入首个可交互元素并被限制在浮层内（Tab 循环），Esc 关闭，关闭后焦点回到触发按钮。主按钮在右、次按钮在左；破坏性主按钮用 danger 色。
- **Toast `#toast`**（`role="status" aria-live="polite"`）：右下角，2.5s 自动消失，最多同时 1 条；只报结果，不报实现细节。
- **错误横幅 `#error-banner`**（`role="alert" aria-live="assertive"`）：页面顶部，含中文 `message` + 「重试」+「关闭」，不遮挡导航。
- 不做右侧抽屉与多级子弹窗（窄屏与键盘成本高）。

## 7. 文案语气与表单校验文案

统一句式「发生了什么 + 下一步怎么做」，全中文、无「Error/非法/失败」等术语，按钮一律动词。

| 场景 | 文案 |
| --- | --- |
| 标题为空 | 标题不能为空，请用一句话概括问题 |
| 标题超长 | 标题不能超过 120 个字符，请精简后再提交 |
| 描述过短 | 问题描述至少 10 个字符，请补充故障现象 |
| 分类未选 | 请选择工单分类 |
| 口令错误 | 用户名或口令不正确，请重试 |
| 无权访问 | 无权访问该工单，它可能属于其他同事 |
| 已受理冲突 | 该工单已被 li.wei 受理，请刷新后查看 |
| 已关闭 | 该工单已关闭，仅可查看 |
| 评论为空 | 评论内容不能为空，请填写后再发送 |
| 解决说明过短 | 解决说明至少 5 个字符，请写明处理结果 |
| 重开原因为空 | 请说明仍然存在的问题，至少 5 个字符 |
| 空列表 | 当前筛选条件下没有匹配的工单，可调整筛选或清空搜索词 |
| 加载中 | 加载中… |
| 网络/接口异常 | 加载失败，请稍后重试；问题持续请联系 IT 服务台 |

## 8. 响应式断点

| 断点 | 宽度 | 布局变化 |
| --- | --- | --- |
| 桌面 | ≥1024px | 导航单行；列表为表格；详情两栏（2:1）；概览卡片 4 列 |
| 平板 | 768–1023px | 筛选 2 列；详情两栏但侧栏 260px；概览 2 列 |
| 窄屏/移动 | ≤640px | 导航折两行；筛选单列全宽；`.ticket-table thead` 隐藏、`.ticket-row` 折卡片（`data-label` 前缀）；详情单列、操作面板置顶；概览 1 列；按钮最小高度 40px、可点区域 ≥44px；`body { overflow-x: hidden }` 且任何元素不得超宽（NFR-006，375px 校验）。 |

使用纯 CSS `@media` + grid/flex，不使用 JS 布局判断；无水平滚动条是硬性验收项。

## 9. 可访问性清单

1. **键盘**：Tab 顺序 = 导航 → 页头操作 → 筛选 → 列表/表单 → 分页；登录、提单、评论、受理、解决、关闭、重开全部可 Tab+Enter 完成；不使用 `div` 绑定点击而不加 `tabindex`/`role`（优先用 `<button>`、`<a>`）。
2. **焦点**：`:focus-visible { outline: 2px solid #B4600F; outline-offset: 2px }`，不移除默认焦点；模态内焦点陷阱 + 关闭后回焦；路由切换后焦点移到 `h1`（`tabindex="-1"`）。
3. **语义**：`<header>/<nav>/<main>/<section aria-labelledby>`；列表用 `ul/li`、表格用 `table` + `<th scope="col">`；每个控件有可见 `<label for>`，占位符不代替标签。
4. **动态区域**：表单字段错误就地 + `aria-describedby`；提交级错误进 `#ticket-form-error`（`aria-live="assertive"`）；成功与状态变化进 `#toast`（`role="status"`）；加载/空/错误通过 `data-state` 切换并伴随文本。
5. **对话框语义**：`role="dialog" aria-modal="true"`、标题用 `aria-labelledby`、Esc 关闭、焦点回到触发元素。
6. **不靠颜色**：状态与优先级徽标必含中文文字；SLA 风险带 ○/●/▲ 符号与文本（「临近超期，剩余 1 小时」「已超期 2 小时」）。
7. **对比度**：正文 ≥ 4.5:1、大号数字 ≥ 3:1、输入框边框相对 surface ≥ 3:1；不使用纯色块承载必读文字。
8. **减少动效**：`prefers-reduced-motion: reduce` 下取消过渡与位移，浮层改为直接显隐。
9. **文本放大**：使用 rem/px 混合可缩放，200% 缩放不出现纵向裁剪（不设固定高度卡片）。
10. **表单状态**：错误时 `aria-invalid="true"`，提交后焦点移到第一个出错字段。
11. **语言**：`<html lang="zh-CN">`，按钮文案描述结果（「确认已解决」而非「确定」），提供必要的 `aria-label`（如分页按钮）。

## 10. 前端交接清单

- [ ] `index.html`：`<html lang="zh-CN">`、`<div id="app">`、引用 `/static/styles.css` 与 `/static/app.js`；含 `#error-banner`、`#toast` 容器；无任何外链资源。
- [ ] `styles.css`：按第 2–4 节用 CSS 自定义属性落令牌（`:root{--color-brand:#0B5D52;…}`）；实现徽标（`data-status`/`data-priority`）、表格→卡片折叠（≤640px）、`:focus-visible`、`prefers-reduced-motion`、骨架行、柱状图。
- [ ] `app.js`：hash 路由表（`#/login`、`#/my-tickets`、`#/tickets/new`、`#/tickets/{code}`、`#/workbench`、`#/overview`）与角色重定向；保留契约 §3.2 全部 id 与 `data-action`/`data-metric`/`data-drill`/`data-status`/`data-priority`/`data-state` 锚点；`#/workbench` 解析 hash 查询串并回填筛选控件。
- [ ] 单一 `escapeHtml()`（转义 `& < > " '`）或 `textContent`；禁止把 API/用户文本拼进 `innerHTML`（标题、描述、评论、事件 note、错误 `message`、显示名、分类名全在此列）。
- [ ] 所有列表计数取接口 `total`；分页参数 `page`/`page_size`（默认 20）；`page` 越界渲染空态但保留计数。
- [ ] 401 清空视图跳 `#/login`；不在 localStorage 存口令；`credentials: 'same-origin'` 带上 Cookie。
- [ ] 时间：接口为 UTC ISO（`...Z`），展示一律 `new Date(s).toLocaleString('zh-CN', {hour12:false})` 本地化；工单号用等宽字体。
- [ ] 状态渲染矩阵：employee 不渲染受理/优先级/指派/解决入口；agent 不渲染 `#nav-overview`；`#action-close`/`#action-reopen` 仅提交人 + 状态 resolved；`closed` 隐藏全部写入口并展示只读提示。
- [ ] 操作失败用 toast + `error.message` 原样展示，不覆盖用户已填内容；操作成功就地更新 DOM 后刷新事件/评论/列表。
- [ ] 375px 自查：无横向滚动、导航可换行、卡片字段带中文前缀。
- [ ] 键盘自查：登录 → 提单 → 评论 → 受理 → 解决 → 关闭/重开，全程可不使用鼠标。
