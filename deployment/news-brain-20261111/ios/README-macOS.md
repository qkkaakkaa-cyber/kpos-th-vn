# 泰国中文社 Mac 版（原生 SwiftUI）

状态：1.0 (11) 已在 Xcode 完成 Release 构建，并打包为 [DMG](../../mac-brand-20261112/泰国中文社-macOS-1.0-build11.dmg)。安装包包含 arm64 和 x86_64，使用 Apple Development 签名，供本地测试。

## 工程
- 工程：`deployment/news-brain-20261111/ios/ThaisNewsMac.xcodeproj`（独立工程，不改 iOS 工程）
- Target / Scheme：`ThaisNewsMac`（共享 scheme 已放在 `xcshareddata/xcschemes`）
- 系统要求：macOS 14.0；Xcode 16（工程用了同步文件夹，和 iOS 工程一样）
- Bundle ID：`com.thaichinese.newsvideo`（和 iOS 相同，方便做通用购买；要分开的话改这一处）
- 测试包使用 `CURRENT_PROJECT_VERSION=11` 构建，Team `KR98RKMC6T`，自动签名
- 构建：`xcodebuild -project ThaisNewsMac.xcodeproj -scheme ThaisNewsMac -configuration Debug build`

## 文件
| 位置 | 内容 |
|---|---|
| `ThaisNewsMac/` | Mac 版全部源码、资源目录、隐私清单（同步文件夹，新增文件自动进 target） |
| `ThaisNewsMac.entitlements` | App Sandbox、出站网络、用户选择的文件读写 |
| `ThaisNews/Core/API.swift`、`Models.swift`、`Keychain.swift` | 和 iOS 共用，工程里按引用加入，**没有改动** |

iOS 工程和服务端的已有文件都没有因为 Mac 版而改动。`ProcessingNotice` 在 iOS 里定义在界面文件中，Mac 版在 `MacSupport.swift` 里放了同结构的一份。

## 页面和接口
| 页面 | 文件 | 接口 |
|---|---|---|
| 登录、账号 | `LoginView.swift`、`MacSession.swift` | `POST /login`、`GET /me`、`POST /logout`、`GET /options` |
| 新闻、全文 | `NewsView.swift` | `GET /feeds`、`GET /article?url=`、`/article/images/{key}` |
| 新闻大脑（热词、搜索、事件详情） | `BrainView.swift` | `GET /brain/events?days=1|3|7`、`/brain/search`、`/brain/events/{id}`、`/brain/events/{id}/sources` |
| 事件全文（正文 / 时间线和来源） | `StoryView.swift` | `GET /tuwen/story?url=&record_id=` 轮询 |
| 制作确认（快讯、深度） | `GenerateSheet.swift` | `POST /jobs`（含 `story_background`、已选图） |
| 一键找图、图文稿、下载素材、上传素材 | `ToolsViews.swift` | `/tuwen/images`、`/tuwen/copy`、`/tuwen/files/{key}`、`POST /tools/download`、`/tools/download/{id}[/file]`、`POST /uploads`、`POST /jobs/upload` |
| 任务记录 | `JobsView.swift` | `GET /jobs`、`/jobs/{id}`、`/jobs/{id}/script|video|cover|cancel|retry` |

权限：侧栏按 `user.features` 和 `/options` 显示。新闻大脑只在泰国工作区且 `news_brain` 为真时出现；深度、图文、上传、下载各自按开关显示。

导航：每个工具都是推入的独立页面，返回回到原来的新闻或事件。每个侧栏栏目各自记住页面层级。找图结果、已选图片、事件全文、图文稿按新闻链接保存在 `Workbench` 里，返回后还在；回到新闻或事件全文点生成时，已选图（至少 2 张）会带入确认页。

新闻大脑计数：请求带 `days`，数字和档位用服务端返回的 `source_count`、`heat`（见 `deployment/brain-counts-20261112/`）。服务器还没更新时，页面会注明数字是累计数，并用同一算法在本机分档。

## 沙盒、凭据、隐私
- 登录令牌存钥匙串（服务名和 iOS 相同），不写入 UserDefaults。
- 文件只通过系统的选择面板读写：上传用文件选择器，保存视频、封面、图片、素材用保存面板或文件夹选择器。
- 分享：成片先下到 App 的临时目录，再交给系统分享菜单。
- 隐私清单 `PrivacyInfo.xcprivacy` 从 iOS 版复制，内容相同。
- AI 处理说明：第一次用生成类功能前弹出确认，同意记录只存本机，和 iOS 一致。

## 首次构建后请检查
1. 登录：工号登录、管理员登录、退出再进仍保持登录（钥匙串在沙盒下读写正常）。
2. 热词：今天 / 3 天 / 7 天切换后数字和大小变化；点热词进事件详情。
3. 全文：新闻和来源报道都能打开全文和配图。
4. 两种制作确认：快讯、深度各走一次到确认页，核对时长、配音、配乐和「带入事件正文」，点「确认生成」前不应有任务产生。
5. 任务记录：进度刷新、终止、重新生成、保存视频和封面、分享。
6. 工具页：找图选 2 张后返回新闻，页面提示已选；图文稿复制；下载素材保存；上传素材生成。

## Build 11
- 图文页可以选择新闻、打开历史图文稿、修改标题和正文。Facebook 公司主页发布依赖服务器返回的账号权限，Mac 图文走文字发布。
- 记录页支持播放和系统分享成片、编辑口播稿重新生成，以及失败后确认重试。手动上传的进度可在记录中查看，草稿在本次登录期间保留。
- 深度制作支持填写参考视频链接或上传本机视频。新闻大脑独立的事实核对和事件成稿页仍未接入。TikTok 和抖音可使用系统分享或保存文件。

## 上架依赖（Codex 接手）
- App Store Connect 给现有 App 加 macOS 平台（同 Bundle ID），或另建记录；Mac 签名证书和描述文件。
- Mac 截图、分类（新闻）、隐私问卷沿用 iOS；审核用测试账号。
- 出口合规已在 Info 里声明不使用非豁免加密。
- 图标由 iOS 图标缩放并加圆角生成，建议设计确认。

## 后端依赖
- 现有 `/api/mobile/v1` 即可登录、看新闻、生成和看任务。
- 事件全文的完整正文和「带入事件正文」依赖 `deployment/story-flow-20261112/` 的服务端改动。
- 日期范围计数和 `heat` 依赖 `deployment/brain-counts-20261112/` 的服务端改动。
- 新闻大脑和下载工具目前只在 27 号机试用环境开通；正式服务器未开通时这些栏目不会出现。
