# EGM for Oh My Pi (`egm-omp`)

> 非官方轻量级兼容性镜像，持续追踪上游 [`google/elephant-goldfish-model`](https://github.com/google/elephant-goldfish-model)（Apache-2.0），并自动生成可直接安装到 **Oh My Pi (`omp`)** 的兼容版本。

本仓库**不会修改任何 EGM 技能正文**，所有 `skills/`、`agents/`、`resources/` 与许可证文件均与上游逐字保持一致，仅保留插件运行所需目录与自动补丁/校验基础设施。

---

## 安装与使用（Oh My Pi）

在 **Oh My Pi (`omp`)** 中添加本镜像市场并安装插件：

```sh
omp plugin marketplace add Uwith/egm-omp
omp plugin install egm@egm
```

### 常用技能调用示例

- `/skill:egm-brainstorm` — 交互式多视角构思与需求澄清
- `/skill:egm-draft` — 起草结构化设计文档
- `/skill:egm-review` — 多视角 Goldfish 独立审查
- `/skill:egm-review-loop` — 自动审查与修复迭代循环
- `/skill:egm-drift-report` — 检查实现与设计文档的漂移
- `/skill:egm-resolve` — 逐项处理审查意见与未决问题
- `/skill:egm-bootstrap` — 为代码库生成/更新目录级 `README.md` 文档

---

## 自动同步与兼容性补丁

GitHub Actions 工作流（[`.github/workflows/sync.yml`](.github/workflows/sync.yml)）每 6 小时自动运行一次（也支持 `workflow_dispatch` 手动触发）：

1. 通过 `scripts/sync_and_patch.py` 浅克隆上游默认分支并比对 `.upstream-sha`；若无变更则直接跳过。
2. 仅同步插件运行所需文件（`.claude-plugin/`、`skills/`、`agents/`、`resources/`、`assets/`、`docs/` 运行文档、`plugin.json`、`LICENSE` / `NOTICE`），剔除站点、测试及其他无关开发文件。
3. **幂等执行两项 `omp` 兼容性补丁**：
   - **技能目录命名规范化**：扫描 `skills/` 下的子目录，若存在下划线（如 `egm_brainstorm`），自动重命名为连字符格式以符合 `omp` 校验规则 `^[a-z0-9-]+$`（若上游已改为连字符，则记录提示）。
   - **移除根目录 `plugin.json` 中的 `$schema`**：若存在 `$schema` 字段则删除并保留其余键序与缩进，避免触发严格校验导致包含 `disable-model-invocation` 的技能被拒；若不存在则保持原文件逐字节不变。
4. 在提交前通过 `scripts/validate.py` 校验 `.claude-plugin/marketplace.json`、`.claude-plugin/plugin.json`、根目录 `plugin.json`、所有 `skills/*/SKILL.md` frontmatter `name` 一致性及 `.upstream-sha`；仅在受管运行时文件实际发生变化时更新 `.upstream-sha` 并自动提交推送。

---

## 上游 Issue #186 跟踪与退役说明

本仓库持续关注上游的官方 `omp` 支持进展：

- 上游 Issue：[`google/elephant-goldfish-model#186`](https://github.com/google/elephant-goldfish-model/issues/186)（*Verify support in Oh My Pi (omp)*）
- CI 每次运行时都会检查该 Issue 的状态；一旦 Issue #186 关闭，Action Summary 将发出显著提醒：**上游可能已合入官方 omp 支持，请评估是否退役本仓**。

---

## 本地运行同步与校验

```sh
# 1. 执行一次同步与补丁
python3 scripts/sync_and_patch.py

# 2. 校验仓库结构与兼容性约束
python3 scripts/validate.py

# 3. 运行单元测试
python3 -m unittest discover -s tests -v
```

---

## 许可证与署名

- 上游项目：[google/elephant-goldfish-model](https://github.com/google/elephant-goldfish-model)
- 许可证：[Apache License 2.0](LICENSE)（完整保留上游 `LICENSE` 与署名信息）
