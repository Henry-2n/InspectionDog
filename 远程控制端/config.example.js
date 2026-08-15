// 远程控制端配置模板（config.example.js）
// 使用前复制为 config.js 并按机械狗实际 IP 修改：
//
//     cp config.example.js config.js
//
// config.js 已被 .gitignore 忽略，不会提交到公开仓库。
const CFG = {
  pythonServer: "http://192.168.1.100:5000",
  yoloStats:    "http://192.168.1.100:8080/stats",
  videoStream:  "http://192.168.1.100:8080/stream",
  streamRetryMs: 5000
};
