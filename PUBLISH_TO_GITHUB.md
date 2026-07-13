# Publish to GitHub / 发布到 GitHub

The connected GitHub integration used to build this release returned `403 Resource not accessible by integration` for repository content writes. The package is therefore prepared as a complete source archive and Git bundle, but it was not uploaded automatically.

当前绑定的 GitHub 连接在写入仓库内容时返回 `403 Resource not accessible by integration`。因此已经生成完整源码压缩包和 Git bundle，但没有自动上传成功。

## Recommended repository / 建议仓库

- Owner: `Gbighe`
- Repository: `offline-compute-node`
- Visibility: Public
- Default branch: `main`
- License: MIT

## Publish the extracted source / 发布解压后的源码

Create an empty public repository named `offline-compute-node`, without initializing README or license. Then publish the extracted package as the repository root.

在 GitHub 新建空白公共仓库 `offline-compute-node`，不要自动生成 README 或许可证。随后将本压缩包解压后的目录作为仓库根目录发布。

## Publish from the Git bundle / 使用 Git bundle 发布

The companion file `offline-compute-node-v1.0.0.git.bundle` contains the complete initial commit. Clone the bundle locally, add the new GitHub repository as `origin`, and push branch `main`.

配套文件 `offline-compute-node-v1.0.0.git.bundle` 已包含完整初始提交。可以在本地克隆该 bundle，添加新建 GitHub 仓库为 `origin`，再推送 `main` 分支。

After publication, the installation URLs already written in both README files will resolve to `Gbighe/offline-compute-node`.

发布完成后，中英文 README 中预写的 `Gbighe/offline-compute-node` 安装地址即可直接使用。
