# 最小示例卡片（example_minimal_card）

一个可直接打包上传的图片模板包，演示以下内容：

- `manifest.json` 的常用字段（包信息、模板 key、渲染宽度、设置页）；
- 相对路径资源引用（`./card.css`、`./card.js`）；
- 宿主注入的 `__internal_get_context` / `__internal_set_viewport`；
- `/template/api/<包id>/placeholder` 解析 PAPI 变量；
- `/template/api/<包id>/options` 读写模板自己的配置；
- 设置页从 `/template/proxy/<包id>/settings.html` 的 URL 里取包 id。

## 打包上传

把本目录**里面的文件**压成 zip（zip 根目录直接是 `manifest.json`）：

```
example_minimal_card.zip
├── manifest.json
├── card.html
├── card.css
├── card.js
├── settings.html
└── icon.svg
```

然后把整个目录（外面多套一层 `example_minimal_card/`）压进去也认。

上传路径：面板 → 扩展管理 → 图片模板 → 上传模板包。

## 触发

1. 上传后，在图片模板页给「最小示例卡片」配置关键词，例如 `我的信息`；
2. 关键词挂在模板 `player_card` 上，可指定服务器（不指定则所有服通用）；
3. 权限档默认「所有人」，也可以改成「已绑定」等；
4. 群里发「我的信息」即可出图。

## 调样式

直接用浏览器打开 `card.html` 会使用假数据（Steve / 示例服），
方便在没有面板的环境里调 CSS。真实渲染时数据来自面板上下文。

## 注意

- `manifest.json` 的 `id` 决定安装后的目录名，改 id 等于换一个包；
- 改完模板建议重新上传覆盖：静态资源有 60 秒缓存，包内深层文件的原地改动
  不一定会被目录指纹探测到；
- 资源引用不要用 `/assets/...` 这种绝对路径，会指到面板根而不是模板包；
- 示例按面板部署在**根路径**编写。若挂在反向代理子路径下（如 `/panel/`），
  `/template/api/...` 这类绝对路径需要自行加前缀；包 id 的提取已用正则，
  不依赖路径层级。
