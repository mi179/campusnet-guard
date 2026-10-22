"""内置帮助文档。"""

USER_GUIDE = """CampusNet Guard 帮助
========================================

普通用户怎么用
----------------------------------------
最简单方式：双击“1-点我启动-校园网守护.exe”。

图形界面里：
1. 第一次打开会要求填写学号、密码和运营商
2. 点“验证并保存”。只有门户返回 success，并且外网探测通过，才会保存
3. 主界面看状态：在线、离线、正在认证、有问题
4. 登录、注销、断线后自动重连、诊断都在主界面。设置收在后面

想无感使用：
打开“设置”，勾选“开机后打开校园网守护”。

如果你使用命令行版本（campusnet 是推荐入口，cyber-lobster 仍兼容）：
1. 第一次使用:
   campusnet setup

2. 开始自动重连:
   campusnet start

3. 看当前账号:
   campusnet list

4. 验证账号是否能登录:
   campusnet verify

5. 出问题时先诊断:
   campusnet doctor

6. 开机自动守护:
   campusnet autostart enable
   campusnet autostart
   campusnet autostart disable

账号和密码保存在哪里
----------------------------------------
账号信息默认保存在当前 Windows 用户的数据目录，不会保存在 EXE 所在目录。

Windows 默认位置:
  %APPDATA%\\campusnet-guard\\config.json

Linux 默认位置:
  ~/.config/campusnet-guard/config.json

macOS 默认位置:
  ~/Library/Application Support/campusnet-guard/config.json

以前的 cyber-lobster 目录、~/.cyber_lobster_config.json 和 ~/.cyber_lobster_key
会在读取时自动复制过来，不会丢掉。

密码不会明文保存。Windows 下使用 DPAPI 保护，只能由当前 Windows 用户读取。

自定义保存位置
----------------------------------------
普通用户不需要改。高级用户可以运行:

  campusnet storage
  campusnet storage D:\\MyData\\campusnet-guard

恢复默认位置:

  campusnet storage --reset

常见问题
----------------------------------------
Q: 换电脑后配置文件能直接用吗？
A: 账号配置可以复制，但 Windows DPAPI 保护的密码不能跨用户/跨电脑解密。
   换电脑后运行 campusnet setup 重新输入密码即可。

Q: 程序放到桌面、下载目录、U盘，会不会影响账号信息？
A: 不会。默认账号信息和程序位置分离。

Q: 开了代理、VPN、游戏加速器或 VMware 网卡，登录失败怎么办？
A: 程序会自己改从物理网卡的地址访问门户，不会改系统路由。
   失败时先给一行能看懂的结论，网卡和地址写在「技术细节」下面。
   需要改 Clash / mihomo / 系统代理时，说明里有可以复制的命令，程序不会代为执行。
   也可以运行 campusnet diagnose 看同样的内容。

Q: 我只想双击 EXE 使用，可以吗？
A: 可以。双击“1-点我启动-校园网守护.exe”，日常只需要看主界面上的状态。
"""


def print_user_guide() -> None:
    print(USER_GUIDE)
