# 图标生成 prompt（方向 A：接线端子）

本文件是 ComfyUI 出图的唯一输入。改这里，不要改 `source.png`。

## 正向 prompt

```text
app icon, dark rounded square tile, deep navy background #0b1018,
a vertical white capsule in the center with a round orange dot above it,
forming a lowercase letter i, two thin blue signal lines entering from the
left and converging into the base of the capsule, minimal flat vector style,
high contrast, centered composition, no text, no letters other than the i,
crisp edges, 1:1, app icon design, dribbble style
```

## 负向 prompt

```text
text, watermark, gradient mesh, photo, 3d render, glossy, bevel, drop shadow,
multiple objects, clutter, thin strokes, low contrast, blurry, jpeg artifacts,
signature, frame, border radius inconsistency
```

## 参数基线

| 项 | 值 |
|---|---|
| 分辨率 | 1024×1024 |
| 采样步数 | 8（Lightning LoRA）或 25（常规） |
| CFG | 1.5（Lightning）或 4.0 |
| 构图约束 | 主体居中，四周留 ≥ 96 px 安全边距 |
| 风格 | 扁平矢量、无渐变网格、无高光 |

## 出图后处理

1. 选图：16 px 缩略仍能认出"竖线 + 橙点"的那一张。
2. 去背/居中：`scripts/make_icon.py` 假设已是不透明底图；若生成图带背景，先抠图再放入
   `assets/icon/source.png`。
3. 重跑 `python scripts/make_icon.py` 生成 `icon.ico` 与 `src-tauri/icons/*.png`。

## 记录

生成后在本目录补 `生成记录.md`：模型名、seed、步数、耗时、选中的候选编号。
