# ChemKit (`tools/chemkit`)

轻量生化材确定性计算与公开物性检索工具包，采用「一核两壳（Core + CLI / 可选 MCP）」设计，随 `material-response-inference` 仓库一同分发，并用独立 `pyproject.toml` 隔离可选科学依赖。

## 安装

```bash
# 零额外依赖安装（即可使用精确质量、质量平衡、谱图寻峰、PubChem/专利直查）
pip install -e tools/chemkit

# 按需安装 PDF 表格抽取 / 系统凭证库 / MCP 壳
pip install -e "tools/chemkit[pdf,keyring,mcp]"
```

## 常用 CLI（全部输出标准 JSON）

```bash
chemkit mass C12H11NO --adducts
chemkit steps 192.12 250.16 308.20 366.24
chemkit balance recipe.json --detect-limits
chemkit spectrum sample.csv --prominence 0.05
chemkit pubchem "4-hydroxydiphenylamine"
chemkit patent US4328182A
```
