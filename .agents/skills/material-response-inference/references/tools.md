# 工具和可访问性

只按实际需要选用，目录仅供协调者参考。使用前在实际代理环境抽查相同操作，确认能读到所需字段或段落。区分免费方式、访问授权、可调用性和已读内容。网页与本地 Python 网络能力分别测试。禁止自动产生新费用、发送未授权资料或绕过权限。

| 可用条件 | 建议 |
|---|---|
| 无需额外配置 | 原生公开网页优先回读公开论文、专利原文、厂商 TDS、手册与标准预览。网页可打开不代表站内检索可用 |
| 无密钥公开接口 | 允许本地联网时用下方工具。独立网页路径不开放项目文件，必要时冻结后由协调者补查并标记来源 |
| 建议按需配置 | 常需引用网络优先考虑 OpenAlex，其次按实际需求选择 Semantic Scholar 密钥、Unpaywall 联系邮箱或 EPO OPS 凭据。未集成账号和付费调用 |
| 需本地工具或授权 | PDF 文本、OCR、RDKit 和仪器专有格式按需配置。无许可、不支持自动查询或需登录的资源改用可公开原件或授权的人工结果 |

从 Skill 目录运行 `python3 scripts/resources.py local` 检查模块和命令是否存在。用 `python3 scripts/resources.py 服务名 --public "已允许的公开字段"` 逐项核实。结果按结构与关键字段检查，非成功返回非零退出码。检索返回一页摘要供定位，不能代表完整覆盖。只用公开检索词，错误输出也可能包含请求 URL。

| 操作 | 服务名 | 2026-12-14 开发环境无密钥抽查 |
|---|---|---|
| DOI 核对 | crossref、openalex、semantic | 均读取题名和匹配标识 |
| 论文检索 | crossref-search、openalex-search | 前者可读，后者连接失败。DOI 核对成功不能外推出检索可用 |
| 名称查 CID、CID 查分子式、名称解析 | pubchem、pubchem-cid、opsin | 三项可解析。结构指认仍需独立证据 |

网页无法读取时，记下限流、登录、空壳或格式问题及查阅范围，寻找原件或替代来源。遵循 Retry-After，必要时记录预警。访问失败不能作为反证。无法直接读取数据时保留不确定性。
## 各阶段如何选择工具

| 环节 | 第一选择 | 何时切换 | 交付物 |
|---|---|---|---|
| 资料整理、审核 | 本地原始文档、原始数据、PDF 页面或表格、Python 单位与范围核对 | 扫描件用本地 OCR 再对原图。方法和版本有疑问时查标准或仪器手册 | 样品、测试方法、原始值与单位、来源页、缺失项和修订号 |
| 拆解和规划 | 本地信息矩阵、重复项和冲突检查 | 对未识别的专业术语仅做必要的术语核查，记录影响，不预搜潜在配方 | 独立问题、辅助信息、隐藏字段、研究设置和首轮计划 |
| 论文和机理 | 原生网页、OpenAlex、期刊原文 | 找到关键论文后补引用链，付费墙改找开放版或作者存档 | 论文、版本、依据段落、研究体系及适用条件 |
| 专利和工艺 | Google Patents 与相关专利局 | 查原始语言、同族和引用。自动取数有需求时用 OPS | 公开号、同族、章节、实施例、对比例、测试与工序 |
| 产业应用 | 对应厂商官网及官方文件 | 产品别名未知时用选材平台发现牌号，再回到厂商 | 厂商、牌号、地区、文件修订日期、数据类别、典型值与保证值 |
| 物质和材料核对 | PubChem、谱库或材料数据库 | 有明确结构问题才调用 OPSIN 或本地 RDKit | 物质身份、盐型、相态、检测条件和匹配限制 |
| 冻结、并集和复核 | 本地原件、哈希、Python、独立复核 | 优先重开影响优先级、排除、配方工序、数值门槛的原始来源 | 主张到原件的位置、支持方向、纠错记录及可区分的预测 |

首轮各独立路径使用同样的资源选择标准，按路径分别记录查询和结果。公共服务限流按项目统一协调。冻结前不共享命中结果、推荐词、文件目录或检索缓存内容。冻结后才做跨路径去重和引用追踪。

## 资料入口

**公共接口**可进行适量程序查询。**账户接口**先核实授权和额度。**网页或人工**用于查找及回读，不能据此假定允许自动抓取。**本地**无需把原数据提交到外部。网页需登录、脚本渲染或有访问限制时换来源并记录实际可读层级。

### 论文、原始实验与更正

| 入口 | 使用方式及限制 |
|---|---|
| [OpenAlex](https://help.openalex.org/api/authentication/) · [引用关系](https://help.openalex.org/data/works/citations/) | 公共接口可做少量查询。免费密钥扩大额度，部分操作需密钥。适合跨领域找术语及前后引用 |
| [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/access-and-authentication/) | 公共接口核对 DOI、题名和出版信息。按响应头限制并发，查到 DOI 不代表正文支持主张 |
| [Crossref Retraction Watch](https://www.crossref.org/documentation/retrieve-metadata/retraction-watch/) | 复核关键论文的撤稿和更新记录，回查出版方通知。未发现记录不证明没有争议 |
| [Semantic Scholar](https://webflow.semanticscholar.org/product/api) · [接口说明](https://api.semanticscholar.org/api-docs/) | 引用和相似论文补查。部分接口需要密钥，匿名流量共享限制 |
| [J-STAGE](https://www.jstage.jst.go.jp/static/pages/JstageOverview/-char/ja) | 日文期刊与相关行业研究。根据单篇实际能否查看全文记录访问层级 |
| [OpenAlex 开放版本信息](https://help.openalex.org/data/works/open-access/) · [Unpaywall](https://data.unpaywall.org/products/api) | 查合法开放版本。核对版本、补充材料与页码。Unpaywall 官方接口说明要求使用联系邮箱，未代填邮箱或调用该接口 |

### 专利与工艺

| 入口 | 使用方式及限制 |
|---|---|
| [Google Patents](https://patents.google.com/) | 网页发现公开文本、关键词、分类及专利族。对关键工艺回查原语言和原图表 |
| [中国国家知识产权局检索系统](https://pss-system.cponline.cnipa.gov.cn/conventionalSearch) · [官方说明](https://www.cnipa.gov.cn/art/2022/7/26/art_53_176815.html) | 中国申请人、发明人和中文全文。当前工具未直接取得系统内页，按人工或已有授权会话处理 |
| [J-PlatPat](https://www.j-platpat.inpit.go.jp/) | 日本公报与日本厂商技术路线，适合原文核对，交互式网页 |
| [WIPO PATENTSCOPE](https://www.wipo.int/en/web/patentscope) | 追查 PCT 公开文件，核对同一方案在不同语言版本中的披露 |
| [Espacenet](https://www.epo.org/en/searching-for-patents/technical/espacenet) | 供人工查阅专利族和相关文献。官方明确不支持自动搜索 |
| [EPO OPS](https://www.epo.org/en/searching-for-patents/data/web-services/ops) | 程序检索欧洲专利局数据需注册凭据，启动前复核额度与授权 |

权利要求、说明书一般描述、已完成实施例、预言式实施例、对比例应分别标注。同一家厂商申请过专利仅说明公开披露过路线，不能直接认定市售品采用了对应配方。

### 商业原料、产品文件与方法依据

| 入口 | 使用方式及限制 |
|---|---|
| [SpecialChem](https://www.specialchem.com/) · [聚合物添加剂目录](https://www.specialchem.com/polymer-additives) | 按用途、类别和供应商发现牌号。具体字段以可访问范围为准，二次目录回到原厂复核 |
| [CAMPUS Plastics](https://www.campusplastics.com/) | 热塑性塑料牌号和性能对照，检查标准、试样、状态和单位。主页自动读取受限，部分牌号页可索引 |
| [国家标准全文公开系统](https://openstd.samr.gov.cn/bzgk/std/) · [ISO](https://www.iso.org/standards.html) · [ASTM](https://www.astm.org/) | 核验标准编号、版本、方法及适用范围。无全文时明确未核对条款 |

商业资料先看样品牌号、地区、日期、版本及测试条件。手册的数据只支持对应产品的具体命题。代理商镜像、目录和厂商原件有相同来源时合并记录。网页摘要和营销宣传只作线索。

### 结构、谱图与材料性质

| 入口 | 使用方式及限制 |
|---|---|
| [PubChem PUG REST](https://pubchem.ncbi.nlm.nih.gov/docs/pug-rest-tutorial) | 公共接口核标识和离散分子结构，项目合计不超过每秒 5 请求，默认采用更低速率 |
| [OPSIN](https://www.ebi.ac.uk/opsin/) · [RDKit](https://www.rdkit.org/docs/) | 系统名称转结构并在本地做结构规范化、相似性及子结构检查。私有名称优先留在本地。解析成功不证明结构鉴定正确 |
| [NIST Chemistry WebBook](https://webbook.nist.gov/chemistry/) · [AIST SDBS](https://sdbs.db.aist.go.jp/) | 有机物参考谱与物性。核对样品状态、谱种、仪器和测试条件。SDBS 本轮查到官方索引，未实测谱图下载 |
| [MassBank](https://massbank.eu/MassBank/) | 本次网页只显示隐私选项，另需核实可用接口。取得原始记录后核对前体、加合形式、离子模式和碰撞条件，标明不匹配项 |
| [Crystallography Open Database](https://www.crystallography.net/cod/) | 晶体结构与物相参考。保留晶型和数据来源，单独的元素信息不足以确认晶相 |
| [Materials Project](https://docs.materialsproject.org/downloading-data/using-the-api/getting-started) | API 需账号密钥。计算值与实测值分开保存，确认对象与目标材料可比 |
| [NIMS PoLyInfo](https://polymer.nims.go.jp/en/) | 聚合物结构、性质与文献。需要 DICE 注册及 MatNavi 申请，官方禁止大量获取，作为授权用户的定向核查入口 |

