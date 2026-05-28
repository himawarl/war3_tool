# 外部程序调用脚本执行器

本文档用于给其他程序集成打包后的脚本执行器。外部程序只需要准备流程目录和参数，然后启动 exe。

## 推荐调用方式

```powershell
war3-tool-runner.exe --flow-dir F:\flows\kk_bsyzz --param run_count=10
```

开发环境等价命令：

```powershell
uv run python scripts\create_room_then_start_game.py --flow-dir F:\flows\kk_bsyzz --param run_count=10
```

## 打包目录布局

如果把执行器放到 `bin` 目录，推荐让 `asserts` 和 `bin` 平级：

```text
runtime/
  bin/
    war3-tool-runner.exe
  asserts/
    image_steps/
      kk_bsyzz/
        workflow.toml
        *.toml
        template_images/
          *.png
    debug_previews/
```

这种布局下，执行器默认会把 `bin\..` 当作运行根目录：

- 回退模板图片目录：`runtime\asserts\template_images`
- 如果流程目录内存在 `template_images`，优先使用：`runtime\asserts\image_steps\kk_bsyzz\template_images`
- 旧流程没有自带图片目录时，才回退到：`runtime\asserts\template_images`
- 默认调试预览目录：`runtime\asserts\debug_previews`
- 流程目录仍然由外部程序传入，避免在代码里写死具体流程包。

调用示例：

```powershell
runtime\bin\war3-tool-runner.exe --flow-dir runtime\asserts\image_steps\kk_bsyzz
```

外部程序如果从其他工作目录启动 exe，建议传绝对路径：

```powershell
F:\runtime\bin\war3-tool-runner.exe --flow-dir F:\runtime\asserts\image_steps\kk_bsyzz
```

## 流程目录

使用文件夹形式，不建议直接传 zip。执行器会直接读取 TOML 和模板图片，也会写调试预览。

目录内必须包含固定入口文件：

```text
workflow.toml
```

示例目录：

```text
kk_bsyzz/
  workflow.toml
  kk_创建密码房间.toml
  kk_war3_游戏开始.toml
  kk_war3_魔化.toml
  kk_war3_修改属性_10_1.toml
  kk_war3_异界入侵_11_1.toml
  kk_war3_存档流程.toml
  kk_war3_塔罗会.toml
  kk_war3_万界楼.toml
  kk_war3_黑市商店.toml
  kk_war3_华山论剑.toml
  kk_war3_游戏结束.toml
```

## workflow.toml 格式

```toml
[workflow]
name = "不思议之战"
run_count = 10
room_flow = "room"
ready_flow = "game"
ready_step = "start_game"
close_process_before_room = "War3.exe"
room_retry_error_contains = [
  "direct_password_box",
  "room_password_box",
  "Neither 2a password dialog nor 2b existing-room prompt",
]
order = ["game", "attribute", "invasion", "save"]

[flows]
room = "kk_创建密码房间.toml"
game = "kk_war3_游戏开始.toml"
attribute = "kk_war3_修改属性_10_1.toml"
invasion = "kk_war3_异界入侵_11_1.toml"
save = "kk_war3_存档流程.toml"

[params]
run_count = 10
difficulty_image = "难度49_4.png"
cg_yj = true
lab_time = 30

[param_meta.difficulty_image]
label = "难度选择图片"
type = "image"
exposed = true
group = "游戏开始"

[param_meta.cg_yj]
label = "挑战异界入侵"
type = "bool"
exposed = true
group = "异界入侵"

[param_meta.lab_time]
label = "实验室停留时间"
type = "int"
unit = "second"
exposed = true
group = "存档"
```

`[workflow].order` 表示每一轮房间就绪后的子流程执行顺序。`room_flow` 指定房间创建流程，`ready_flow` 和 `ready_step` 指定用于判断房间是否已经就绪的步骤。脚本代码不再写死具体流程文件或具体步骤名，这些都由 `workflow.toml` 决定。

## 模板图片目录

默认模板图片目录按下面顺序解析：

```text
1. 命令行 --template-dir 指定的目录
2. 流程目录下的 template_images，例如 kk_bsyzz/template_images
3. 运行根目录下的 asserts/template_images
```

如果外部程序把模板图片放在其他目录，需要传：

```powershell
war3-tool-runner.exe --flow-dir F:\flows\kk_bsyzz --template-dir F:\flows\template_images
```

建议外部程序准备：

```text
runtime/
  kk_bsyzz/
    workflow.toml
    *.toml
    template_images/
      *.png
```

然后调用：

```powershell
war3-tool-runner.exe --flow-dir F:\runtime\kk_bsyzz
```

## 全局参数

全局参数统一写在 `workflow.toml` 的 `[params]`，也可以由命令行覆盖。子流程 TOML 里仍然可以用 `{param_name}` 引用这些参数。

参数展示信息写在 `[param_meta.<参数名>]`，用于给外部程序或界面显示中文名，不参与脚本执行：

```toml
[param_meta.replace_gold]
label = "塔罗会替换金色"
type = "bool"
description = "识别到金色卡牌后是否直接点击替换。"
```

推荐字段：

```text
label        中文展示名
type         bool / int / float / string
             image 表示图片路径参数，值可以是模板图片文件名、相对路径或绝对路径
exposed      可选，true 表示给外部程序配置；不填或 false 表示内部参数
group        可选，配置界面分组
unit         可选，ms / second / minute 等
description  可选，给配置界面展示的说明
options      可选，字符串枚举列表
```

外部程序挑选控制参数时，只读取 `exposed = true` 的条目，然后从 `[params]` 里取同名默认值。没有暴露的参数仍然是全局默认值，但不需要展示，也不需要传给执行器。
`type = "image"` 的参数如果用户没有选择新图片，就不要传该参数，执行器会继续使用 `[params]` 里的默认图片。

示例逻辑：

```text
for name, meta in workflow.param_meta:
  if meta.exposed == true:
    show(label=meta.label, default=workflow.params[name])
```

命令行覆盖优先级更高：

```powershell
war3-tool-runner.exe --flow-dir F:\flows\kk_bsyzz --param run_count=3 --param cg_yj=true --param lab_time=30
```

参数格式：

```text
--param 名称=值
```

布尔值建议使用：

```text
true
false
```

执行次数参数支持：

```text
run_count
execution_count
执行次数
```

## 常用参数

```text
--flow-dir <目录>              读取目录内 workflow.toml
--flow ID=PATH                 覆盖 workflow.toml 里的某个 [flows] 条目
--template-dir <目录>          模板图片目录
--run-count <整数>             覆盖执行轮数
--param NAME=VALUE             覆盖全局参数，可重复传多个
--password <文本>              固定房间密码
--password-length <整数>       随机密码长度，默认 6
--room-retry-count <整数>      创建房间重试次数，默认 3
--map-download-wait <秒>       疑似下载地图时等待秒数，默认 30
--background-click             使用后台点击
```

## 执行逻辑

每一轮的范围是：

```text
检查 [workflow].ready_flow / ready_step
  如果没识别到，执行 [workflow].room_flow
按 [workflow].order 执行每一个流程
进入下一轮
```

默认执行 10 轮。

## 错误和 fallback

流程 action 失败时：

```text
有 on_failure = "goto:xxx"：跳到 fallback
有 on_failure = "stop"：停止并返回错误
没有 on_failure：默认跳过当前 action，继续下一步
```

图片识别失败时，执行器会额外使用 `0.75` 阈值兜底尝试 5 次。

## 日志和返回值

执行器会把日志输出到 stdout/stderr。外部程序应读取标准输出用于展示或保存日志。

正常执行完成：

```text
退出码 0
```

启动参数错误、流程文件缺失、关键窗口找不到且无法继续等未处理异常：

```text
退出码非 0
```

## 外部程序接口建议

外部程序可以封装一个启动接口：

```text
runScript({
  exePath: "F:\\app\\war3-tool-runner.exe",
  flowDir: "F:\\runtime\\kk_bsyzz",
  templateDir: "F:\\runtime\\template_images",
  runCount: 10,
  params: {
    cg_yj: true,
    lab_time: 30
  }
})
```

转换成命令：

```powershell
F:\app\war3-tool-runner.exe `
  --flow-dir F:\runtime\kk_bsyzz `
  --template-dir F:\runtime\template_images `
  --run-count 10 `
  --param cg_yj=true `
  --param lab_time=30
```

## 注意事项

- TOML 文件使用 UTF-8。
- 中文文件名和中文目录可以使用。
- 模板图片名必须和 TOML 中的 `template = "...png"` 对应。
- 外部程序不要修改执行中的流程目录。需要更新配置时，先停止执行器，再替换目录或文件。
