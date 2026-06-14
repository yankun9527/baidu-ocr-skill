# 百度云 OCR 凭证申请与配置

## 一、申请 API Key / Secret Key

1. 登录百度智能云控制台：https://console.bce.baidu.com/
2. 进入「产品服务 → 人工智能 → 文字识别 OCR」，开通服务（个人实名认证后有免费额度）。
3. 在「文字识别 → 应用列表」中点击「创建应用」，勾选需要的能力（至少勾选「通用文字识别」「表格文字识别」）。
4. 创建完成后，在应用详情里能看到 **API Key** 和 **Secret Key**。

> 注意：这里用的是应用的 API Key / Secret Key（用于 OAuth 换取 access_token），
> 不是控制台的 Access Key / Secret Access Key（那是另一套云资源密钥）。

## 二、配置环境变量

脚本从环境变量读取凭证。以 zsh 为例，写入 `~/.zshrc`：

```bash
echo 'export BAIDU_OCR_API_KEY="你的 API Key"' >> ~/.zshrc
echo 'export BAIDU_OCR_SECRET_KEY="你的 Secret Key"' >> ~/.zshrc
source ~/.zshrc
```

bash 用户改成 `~/.bashrc`。

验证：

```bash
echo $BAIDU_OCR_API_KEY   # 应回显你的 Key
```

access_token 会在首次调用时自动获取，并缓存到 `~/.claude/.baidu_ocr_token.json`
（默认有效期约 30 天，过期自动重取）。如需强制刷新，删掉该缓存文件即可。

## 三、免费额度提示

- 标准版（`general`）通常比高精度版（`accurate`）免费额度更高。
- 通用文字识别默认走高精度含位置版；想省额度时加 `--fast` 切到标准含位置版。

## 四、常见错误码

| error_code | 含义 | 处理 |
|---|---|---|
| 110 | access_token 无效/过期 | 删除 `~/.claude/.baidu_ocr_token.json` 后重试 |
| 17 | 当日调用量超限 | 等次日重置或在控制台购买额度 |
| 18 | QPS 超限 | 降低调用频率、重试 |
| 216201 | 图片格式错误 | 确认是 jpg/png/bmp 等支持格式 |
| 216202 | 图片尺寸/大小超限 | base64 编码后需 < 4M，压缩后重试 |
| 6 | 无权限访问该接口 | 确认应用已勾选对应识别能力 |
| 282000 | 服务端内部错误 | 稍后重试 |

完整错误码见百度官方文档：https://ai.baidu.com/ai-doc/OCR/dk3iqnq51
