# 维护与发布说明

公开仓库：<https://github.com/end-lyeech/endfield-band-uprising-counter>

## 仓库里放什么

源码仓库只放代码、文字说明和许可证：

```text
README.md
LICENSE
requirements.txt
.gitignore
autocounter/              程序源码与第三方 MIT 组件
assets/                   应用图标
docs/                     说明文字（不含界面截图）
launcher/                 启动器源码与构建脚本
tests/                    测试代码与 fixtures/SOURCE.md
```

按项目维护者的选择，以下**游戏截图不会提交到源码仓库**：

```text
reference/                你的对局截图与身份徽章
tests/fixtures/*.jpg      16:9 回归测试截图
docs/screenshots/*.png    软件界面截图
```

这些规则都写在根目录 `.gitignore` 里。源码仓库的 README 也不嵌入截图。  
完整软件包（含截图、`.deps` 和 exe）放在 Releases 附件里。

## 发布新版本

1. 修改并测试源码；运行：

   ```powershell
   & "$env:USERPROFILE\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" -m unittest discover -s tests -p "test_autocounter.py" -v
   ```

2. 提交并推送：

   ```powershell
   git status
   git add .
   git commit -m "feat: 说明这次更新"
   git push
   ```

3. 将新的 Windows 软件包（本地 `dist\环带斗牌自动记牌器-Windows-x64.zip`，上传为 Release 附件 `endfield-band-uprising-counter-win64.zip`）上传到 GitHub 的 **Releases**，标签使用新版本号，例如 `v1.0.2`；不要把 zip 直接提交进 Git。GitHub 会清理附件名中的中文，所以 Release 附件使用英文名。

4. 如果游戏更新导致牌面或布局变化，先在完整本地环境中重新采集截图并校准 `autocounter/layouts.py`、`autocounter/vendor/wb/`；纯代码仓库没有截图时，截图相关回归测试会自动跳过。

## 许可证与素材

- 本项目代码：根目录 `LICENSE`，MIT，版权人 `end-lyeech`。
- 第三方识别组件：`autocounter/licenses/YuuseiP-MIT.txt`，MIT，版权人 YuuseiP，发布时保留。
- 游戏截图与牌面素材权利归原权利人，不属于 MIT 许可覆盖范围；源码仓库不收录截图。
