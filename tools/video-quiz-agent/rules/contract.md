# 交付文件契约 v1

以任务的 input/manifest.json 中的 deliveryTemplate为唯一元信息来源：schemaVersion=1、batchId、ruleVersion、demo=false、status=DRAFT、items数组（仅1个视频）。不要猜ID、标题、时长、版本或指纹。文件名严格使用该任务的outputFilename，包含中文视频标题和唯一任务编号，不再使用固定的quiz-draft.json。

items[0]保留videoId、materialId、videoTitle、durationSeconds、expectedRevision、sourceRevision、sourceDigest，只替换questions，3～6题。不得加入积分、开放比例、分类、批准人等字段。

单选完整结构：
```json
{"id":"q1","type":"single","prompt":"题干","options":[{"id":"a","text":"选项甲"},{"id":"b","text":"选项乙"},{"id":"c","text":"选项丙"},{"id":"d","text":"选项丁"}],"answers":["b"],"explanation":"原文如何支持答案","evidence":{"startSeconds":1,"endSeconds":4,"quote":"对应时间内的逐字原句"},"distractorReasons":{"a":"排除理由","c":"排除理由","d":"排除理由"}}
```

填空完整结构：
```json
{"id":"q2","type":"text","prompt":"按原文补充：这里填写____。","answers":["短词"],"caseSensitive":false,"explanation":"原句依据","evidence":{"startSeconds":1,"endSeconds":4,"quote":"对应时间内的逐字原句"}}
```

题干≤60字，选项默认4个且各≤25字，员工明确要求时可调整为2至10个；填空唯一四下划线空位，答案2～8字。单选答案是选项ID数组，不是字母序号猜测或全文。合理干扰项仍须唯一可排除，不靠荒谬、绝对化或明显不同器官猜题。

引用可跨相邻字幕句，用空格连接；起止必须完整包住引用的字幕段。证据可以来自整段视频，起止时间不得超出视频总时长；unlockPercent仅为答题门槛。阅读稿只清理零宽字符，不代表校正错词；任何纠错建议写review.md，不修改原文证据。

使用技能中的检查程序核对元信息、格式、时长和引用匹配。生成的“题库-中文标题-任务编号.json”可在正式后台“视频题目”中预览导入，也可复制完整JSON到“粘贴题库内容”。后台检查格式、视频和版本；答案是否由证据推出、内容是否准确和适合用户，仍由审核人回听确认后保存。
