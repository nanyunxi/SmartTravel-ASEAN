# 首页目的地卡片图片

## 入库清单

| 城市 | 代表画面 | 原始文件 | 原始尺寸 | 卡片输出 |
| --- | --- | --- | --- | --- |
| 桂林 | 漓江山水、城市与峰林日落 | `originals/桂林.png` | 3073×4096 | `guilin-lijiang-card-800.jpg` / `.webp` |
| 南宁 | 城市天际线与青秀山古建 | `originals/南宁.jpg` | 1440×1920 | `nanning-skyline-card-800.jpg` / `.webp` |
| 柳州 | 柳江、城市建筑与江面夜景 | `originals/柳州.jpg` | 1440×1920 | `liuzhou-liujiang-card-800.jpg` / `.webp` |

## 来源与授权

- 来源：项目提供者从本机桌面交付的本地照片，2026-11-26 收集入库。
- 作者：未知；三张原图 EXIF 均未包含 Artist / Copyright 字段。
- 许可：未知，未随图提供明确授权。当前仅用于本地项目演示；对外发布或商业使用前必须向提供者确认作者与许可。
- 原图保留在 `originals/`，未丢弃、未覆盖。

## 处理规格

- 原图均为 3:4 竖版，采用居中裁切逻辑，未放大低分辨率原图。
- 卡片输出统一为 800×1067，JPG quality 80、progressive、optimize；WebP quality 80。
- 页面使用 `<picture>`，WebP 优先、JPG 回退。
