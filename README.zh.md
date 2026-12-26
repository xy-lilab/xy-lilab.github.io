<h1 align="center">Li Lab</h1>

<p align="center">
  <strong>中南大学湘雅医院 · Li Lab</strong><br>
  衰老生物学湖南省重点实验室 · 皮肤科
</p>

<p align="center"><a href="README.md">English</a> · <strong>简体中文</strong></p>

<p align="center">
  <a href="https://github.com/xy-lilab/xy-lilab.github.io/actions/workflows/deploy.yml"><img src="https://github.com/xy-lilab/xy-lilab.github.io/actions/workflows/deploy.yml/badge.svg?branch=main" alt="Deploy site"></a>
  <a href="https://jekyllrb.com/"><img src="https://img.shields.io/badge/Jekyll-4.4-a72126?style=flat&amp;logo=jekyll&amp;logoColor=white" alt="Jekyll 4.4"></a>
  <a href="https://pages.github.com/"><img src="https://img.shields.io/badge/Hosting-GitHub%20Pages-0852a2?style=flat&amp;logo=github&amp;logoColor=white" alt="Hosted on GitHub Pages"></a>
  <a href="README.md"><img src="https://img.shields.io/badge/Language-EN%20%2F%20中文-0852a2?style=flat" alt="English and Chinese"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-2e7d32?style=flat" alt="MIT License"></a>
</p>

<p align="center">
  <a href="https://www.xy-lilab.com/zh/">访问网站</a> ·
  <a href="https://www.xy-lilab.com/zh/research/">研究方向</a> ·
  <a href="https://www.xy-lilab.com/zh/publications/">学术论文</a> ·
  <a href="https://www.xy-lilab.com/zh/people/">研究团队</a> ·
  <a href="https://www.xy-lilab.com/zh/join/">加入我们</a>
</p>

---

## 研究方向

实验室聚焦三大研究方向：

- **玫瑰痤疮与化脓性汗腺炎** — 发病机制、多组学、临床试验
- **毛发疾病与再生** — 脱发机制、毛囊生物学、再生策略
- **皮肤衰老** — 衰老机制、长寿队列、抗衰干预

## 功能特性

- 中英双语独立内容（`/` 英文，`/zh/` 中文）
- 150+ 篇论文，多维度筛选（研究方向、亚型、论文类型、基础/临床）
- 研究方向详情页，内嵌图形摘要与 DOI 引用
- 团队成员资料与独立详情页
- 每周自动从 PubMed 抓取新论文并基于关键词自动分类
- 每周自动从 OpenAlex 刷新引用数
- Google Analytics (GA4)、Open Graph / Twitter Cards、JSON-LD 结构化数据
- 打印样式优化，移动端响应式
- 微信域名校验

## 技术栈

<table align="center">
  <tr>
    <td align="center" width="100">
      <a href="https://www.ruby-lang.org/"><img src="https://skillicons.dev/icons?i=ruby&amp;theme=light" width="40" height="40" alt="Ruby"><br><sub>Ruby</sub></a>
    </td>
    <td align="center" width="100">
      <a href="https://developer.mozilla.org/docs/Web/HTML"><img src="https://skillicons.dev/icons?i=html&amp;theme=light" width="40" height="40" alt="HTML5"><br><sub>HTML5</sub></a>
    </td>
    <td align="center" width="100">
      <a href="https://developer.mozilla.org/docs/Web/CSS"><img src="https://skillicons.dev/icons?i=css&amp;theme=light" width="40" height="40" alt="CSS3"><br><sub>CSS3</sub></a>
    </td>
    <td align="center" width="100">
      <a href="https://developer.mozilla.org/docs/Web/JavaScript"><img src="https://skillicons.dev/icons?i=js&amp;theme=light" width="40" height="40" alt="JavaScript"><br><sub>JavaScript</sub></a>
    </td>
    <td align="center" width="100">
      <a href="https://www.python.org/"><img src="https://skillicons.dev/icons?i=py&amp;theme=light" width="40" height="40" alt="Python"><br><sub>Python</sub></a>
    </td>
    <td align="center" width="100">
      <a href="https://github.com/features/actions"><img src="https://skillicons.dev/icons?i=githubactions&amp;theme=light" width="40" height="40" alt="Actions"><br><sub>Actions</sub></a>
    </td>
  </tr>
</table>

- [Jekyll](https://jekyllrb.com/) 4.4 静态站点生成器
- [Jekyll-Scholar](https://github.com/inukshuk/jekyll-scholar) — 基于 BibTeX 的论文管理
- [jekyll-imagemagick](https://github.com/chrispifer/jekyll-imagemagick) — 自动生成响应式 WebP
- [GitHub Pages](https://pages.github.com/) 托管 + GitHub Actions 部署
- CSS：自建设计令牌系统（不用框架）
- 字体：Merriweather、Source Serif 4、Source Sans 3、Noto Serif SC、Noto Sans SC

## 本地开发

需要 Ruby 3.3+ 与 ImageMagick。

```bash
bundle install
bundle exec jekyll serve
# → http://127.0.0.1:4000
```

说明：首次构建会通过 ImageMagick 生成数百张 WebP 缩略图，约 45 秒；后续图片未变动时增量构建。

## 项目结构

```
_includes/          公共组件（head、nav、footer、bib 搜索）
_layouts/           页面模板（v2-home、v2-page、v2-people、v2-member-detail、paper-detail）
_pages/v2/          英文页面
_pages/v2/zh/       中文页面
_data/
  members.yml       团队成员资料（双语，sort_key 控制排序）
  research_directions.yml  研究方向叙述（双语）
  i18n/zh.yml       中文 UI 字符串
_bibliography/
  papers.bib        BibTeX 数据库（150+ 条，含 category/type/clinical 字段）
assets/css/         v2-home.css、v2-pages.css、v2-print.css
assets/js/          v2-nav.js、bibsearch.js
assets/img/
  members/          成员照片
  publication_preview/  论文缩略图（自动生成 480/800/1400 WebP）
  logos/            机构 Logo
scripts/
  fetch_publications.py   PubMed → bib（自动分类）
  classify_paper.py       基于关键词的分类器
  update_citations.py     OpenAlex 引用刷新
  fetch_previews.py       论文缩略图抓取
.github/workflows/  CI：deploy.yml、fetch-publications.yml、update-citations.yml
.codex/skills/      仓库内治理规则（面向贡献者，含 AI 助手）
```

## 内容管理

### 添加团队成员

编辑 [`_data/members.yml`](_data/members.yml)：

```yaml
- name: 姓名
  name_en: English Name
  sort_key: "10"           # 同 role 内的排序权重
  role: basic_researcher   # pi | basic_researcher | clinical_researcher | technician
  title: 研究员
  title_en: Research Fellow
  photo: /assets/img/members/xxx.jpg
  email: xxx@csu.edu.cn
  bio: >                   # 段落间用 <br><br> 分隔
    Line 1.<br><br>
    Line 2.
  bio_zh: >
    第一段。<br><br>
    第二段。
```

### 添加论文

向 [`_bibliography/papers.bib`](_bibliography/papers.bib) 追加 BibTeX 条目。请填写 `title`、`author`、`journal`、`year`，并提供 `doi` 或 `pmid`。分类字段（`category`、`subcategory`、`publication_type`、`clinical`、`basic`）驱动 `/publications/` 页的筛选 UI。

先核对唯一书目键、DOI、PMID、作者顺序和贡献角色。2020 年以前或带有 `web_show={false}`、`retracted={true}` 任一标记的论文保留在书目源文件中，不进入中英文成果列表、详情页或站点地图。保留撤稿标记和核查依据。公开展示的论文在中英文详情页共用原始题名和摘要。

#### 团队署名与收录

- 科室、平台用于检索。自动展示的依据为本组成员（含已核实的学生）排名第一，或唯一通讯、全部通讯均属本组。组内外共同通讯时，若没有本组首位作者，须核实论文作者名单的末位也是本组通讯才自动展示。该规则仅用于筛选，不推断通讯主次。其余共同通讯单列待核，即使另有本组后列共同一作也不自动展示。单凭同科、往届学生姓名、邮箱或末位都不足以入选。逐篇决定优先，保留已确认的指南与联合成果，包括 ETS1 和 Biomarkers of aging。人工决定不展示的论文保留在原库，标记 `attribution={excluded}`、`attribution_reason={manual_exclusion}` 和 `web_show={false}`。
- 每周检索 2020 年以来的单位和作者记录，按 PMID 或 DOI 去重。姓名与作者本人的单位逐人核对，学生另对照实验室名单与成果材料。仅把已发表的英文首位作者姓名写入 verified_first_author 用于扩展检索，名单和私人信息不入库。新论文同名不能直接认定身份。仅有后列共同一作单列，不自动展示。保留已核实的团队牵头指南及团体署名。人工结论、隐藏、历史归档和撤稿标记不自动覆盖。逐条保存 attribution（approved、review、excluded）及 attribution_reason，后两类须有 web_show={false}。
- 中英文列表和详情分别显示团队成员的第一、共同第一、通讯或共同通讯角色。`first_author` 和 `corresponding_author` 各自保存完整名单。首位署名可由作者顺序确认，共同一作和通讯须有出版方证据，依据记入 `role_verified`。末位或联系邮箱不能单独证明通讯身份。
- 核对原文全部署名注释后，才能将普通合作成员写入 `lab_collaborators`。其他成员标明角色待核实，纳入通知，按上述规则判断归属。无 DOI 时链接至 PubMed。
- 当期刊声明整篇论文同等贡献，但未指明共同第一且名单包含不连续署名时，按原顺序将完整名单写入 `equal_contributors`。有 `role_verified` 依据时，单独展示团队成员的“同等贡献”，不据此推定共同一作或普通合作。只针对某项工作的同等贡献不使用此标记。
- 作者身份存疑且没有其他独立入选依据时，保留记录并暂缓公开。已有一作及通讯两组贡献标记（`doc_markers`）均可与原作者名单逐人唯一匹配时，其余确认参与的成员可记录为普通合作。角色查询分别统计普通合作和待核实成员。
- 列表中超过 20 位的作者可展开查看，详情页始终显示完整名单。抓取时优先核对 PMC 全文的明确署名标注，自动核实的记录使用 `role_verified={pmc_xml}`。

### 编辑研究方向

编辑 [`_data/research_directions.yml`](_data/research_directions.yml) — 每条包含 `intro` / `intro_zh`（首页项目符号列表）与 `narrative` / `narrative_zh`（详情页长文）。

## 自动化

三条定时工作流，无需人工维护数据新鲜度：

| 工作流 | 触发 | 作用 |
| --- | --- | --- |
| `deploy.yml` | push | 构建 Jekyll 站点，缓存 ImageMagick WebP 产物，部署到 gh-pages |
| `fetch-publications.yml` | 每周 | 从 PubMed 查询新论文，自动分类后追加到 papers.bib |
| `update-citations.yml` | 每周 | 从 OpenAlex 刷新 `citation_count` |

## 设计系统

- **配色**：湘雅红 (`#a72126`) + 中南蓝 (`#0852a2`)
- **字体**：衬线标题 (Merriweather) + 衬线正文 (Source Serif 4) + 无衬线 UI (Source Sans 3)
- **中文字体**：Noto Serif SC（标题）+ Noto Sans SC（正文），PI/成员简历采用两端对齐 + 首行缩进
- **设计令牌**：颜色、字体、间距全部通过 `v2-home.css` 的 CSS 变量管理
- **学术排版细节**：旧式数字、自动连字符、孤行/寡行控制

## 治理规则

仓库内的贡献者规则（含 AI 助手）位于 [`AGENTS.md`](AGENTS.md) 与 [`.codex/skills/xy-lilab-site-governance/`](.codex/skills/xy-lilab-site-governance/)。任何结构性改动前请先阅读。

## 许可证

[MIT](LICENSE)
