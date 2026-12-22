# node-sub

聚合公开免费节点订阅，定时自动更新，输出固定订阅链接。

## 订阅链接（固定不变）

- 通用订阅（base64，v2rayNG / Shadowrocket / sing-box 等）：
  `https://raw.githubusercontent.com/lifei2672540/node-sub/main/sub.txt`
- Clash / Mihomo（OpenClash / Clash Verge 等）：
  `https://raw.githubusercontent.com/lifei2672540/node-sub/main/clash.yaml`
- 明文节点链接：
  `https://raw.githubusercontent.com/lifei2672540/node-sub/main/links.txt`

raw 打不开时可用 jsDelivr 镜像（内容相同，缓存可能慢几小时）：

- `https://cdn.jsdelivr.net/gh/lifei2672540/node-sub@main/sub.txt`
- `https://cdn.jsdelivr.net/gh/lifei2672540/node-sub@main/clash.yaml`

## 更新方式

- 自动：GitHub Actions 每 6 小时跑一次 `extract.py`，抓取全部公开源、去重后覆盖上面三个文件。订阅链接不变，客户端开自动更新即可。
- 手动：仓库 Actions 页 → Update subscription → Run workflow，跑完（约 2 分钟）订阅内容即刷新。

## 说明

- 节点来自脚本内 30 个公开免费源，未做连通性测速，数量多但有失效节点，客户端里做一次延迟测试挑能用的。
- 本仓库为公开仓库，订阅链接任何人可用。
