# 第三方组件许可清单

仓库根 `LICENSE` 是本项目自身的 **MIT** 许可，仅覆盖本项目编写的代码，
**不覆盖**下面这些随仓库分发的第三方文件、资源与协议实现。
本清单只记录仓库里能核实到的事实与当前状态；标为「待核实」的条目
**尚未确认再分发授权**，不代表已经取得许可。

| 组件 | 仓库内位置 | 许可 / 来源证据 | 状态 |
|---|---|---|---|
| ip2region（xdb 查询实现） | `windmoon_panel/core/mc/geoip/util.py` | 文件头写明 `Copyright 2022 The Ip2Region Authors`，`Apache2.0-style license` | 标注 Apache-2.0（见文件头） |
| Lucide 图标 | `windmoon_panel/core/static/icons.svg` | 文件头写明「图标来自 Lucide (https://lucide.dev)，ISC 许可」 | 标注 ISC（见文件头） |
| 阿里云 DataV.GeoAtlas 中国省级边界地图 | `windmoon_panel/core/static/china.svg` | 文件头写明「省级边界数据来自 阿里云 DataV.GeoAtlas，仅供本面板展示使用」；未附许可文本 | **待核实**再分发条款 |
| EasyBot 社区图片模板包（3 套） | `windmoon_panel/core/mc/templates/easybot_image_template_1/`、`easybot_image_template_playerinfo/`、`yuki_playerlist/` | `manifest.json` 的 `author` 为 `MiuxuE`、`雪之下雪乃` 等；包内无 LICENSE 文件 | **待核实**：许可未明 |
| 模板包内压缩的前端库（React / classnames / sweetalert2 等） | 上述模板包 `assets/*.js`、`*.css` | 均为 Vite 构建产物；`easybot_image_template_1/assets/default-CZpzhmut.js` 头注释明确 `sweetalert2 v11.14.5 Released under the MIT License`；其余包内未见逐项许可文本 | sweetalert2 标注 MIT；其余 **待核实**原始许可与归属 |
| 阿里妈妈方圆体 woff2（3 个） | `windmoon_panel/core/mc/templates/easybot_image_template_1/AlimamaFangYuanTiVF-Thin.woff2`、`easybot_image_template_playerinfo/alimama.woff2`、`yuki_playerlist/assets/alimama-BNtgiO4-.woff2` | 字体文件名指向阿里妈妈方圆体；仓库内无字体授权文件 | **待核实**再分发条款 |
| easybot-bridge 协议沿用 | `windmoon_panel/core/mc/protocol.py`、`WindmoonBridge/` 协议实现；`README.md` 致谢段 | `README.md` 写「Apache-2.0」；上游协议仓库未见明确 LICENSE 文件 | **待核实**上游许可 |

## 已移除的第三方资源

- `windmoon_panel/plugins/qq_wordcloud/assets/zt.TTF`（11.8 MB）：内嵌字体名表为
  KaiTi 5.03 / 北京中易电子 / Microsoft supplied font，不允许随项目再分发，已从仓库删除。
  `plugins/qq_wordcloud/wordcloud_gen.py` 的 `_find_font()` 会回退到系统字体
  （Windows 微软雅黑/黑体/宋体，Linux wqy/Noto），不需要打包字体文件。

## 处理建议（尚未执行）

对上述「待核实」条目，正式对外分发前应逐项确认上游许可/授权文件：
不能确认再分发许可的，应替换为自有或明确允许再分发（如 SIL OFL、MIT、Apache-2.0）的等价资源，
并在本清单补记最终依据；不要把「待核实」当作已获授权。
