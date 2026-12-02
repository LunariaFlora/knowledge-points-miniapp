param([ValidateSet('Import','Check','Status')][string]$Action='Status', [string]$Job, [string]$Archive, [string]$TaskDir)
$ErrorActionPreference='Stop'
$Root=Split-Path $PSScriptRoot -Parent
$Utf8=New-Object System.Text.UTF8Encoding($false)
function Save-Json($Path,$Value){[IO.File]::WriteAllText($Path,($Value|ConvertTo-Json -Depth 40),$Utf8)}
function Read-Json($Path){Get-Content -LiteralPath $Path -Raw -Encoding UTF8|ConvertFrom-Json}
function Hash($Path){$stream=[IO.File]::OpenRead((Resolve-Path -LiteralPath $Path));$sha=[Security.Cryptography.SHA256]::Create();try{return [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-','').ToLowerInvariant()}finally{$sha.Dispose();$stream.Dispose()}}
function Compact($Text){[regex]::Replace([string]$Text,'\s','')}
if($Action -eq 'Import'){
 Add-Type -AssemblyName System.IO.Compression.FileSystem
 if(!(Test-Path -LiteralPath $Archive -PathType Leaf) -or (Get-Item -LiteralPath $Archive).Length -gt 8MB){throw '请选择有效的视频材料压缩包（不超过8MB）。'}
 $zip=[IO.Compression.ZipFile]::OpenRead((Resolve-Path -LiteralPath $Archive))
 try{
  $allowed=@('本次视频材料.md','任务指令.txt','input/原始字幕.srt','input/字幕.srt','input/cues.json','input/manifest.json','input-lock.json','state.json','output/')
  if($zip.Entries.Count -ne $allowed.Count){throw '材料文件数量不符。'}
  $entries=@{};$task=$null;$total=0
  foreach($entry in $zip.Entries){
   if($entry.FullName -cnotmatch '^(v[1-9]\d*-[a-f0-9]{10})/(.+)$'){throw '材料路径无效。'}
   if($task -and $task -cne $Matches[1]){throw '压缩包不能混合多个任务。'}
   $task=$Matches[1];$relative=$Matches[2]
   if($relative -cnotin $allowed -or $entries.ContainsKey($relative) -or $entry.Length -gt 8MB){throw '压缩包含不允许或重复的文件。'}
   $total+=$entry.Length;if($total -gt 20MB){throw '解压后的材料过大。'}
   $entries[$relative]=$entry
  }
  $tempBase=Join-Path ([IO.Path]::GetTempPath()) ('video-quiz-'+[Guid]::NewGuid().ToString('N'))
  $dir=Join-Path $tempBase $task
  New-Item -ItemType Directory -Path "$dir/input","$dir/output" -Force|Out-Null
  foreach($relative in $allowed){
   if($relative.EndsWith('/')){continue}
   [IO.Compression.ZipFileExtensions]::ExtractToFile($entries[$relative],(Join-Path $dir $relative),$false)
  }
 }finally{$zip.Dispose()}
 $m=Read-Json "$dir/input/manifest.json";$t=Read-Json "$Root/toolkit.json";$lock=Read-Json "$dir/input-lock.json"
 if($m.job -cne $task -or $m.requiredToolkitVersion -cnotin @('0.5',$t.toolkitVersion) -or $m.taskFormatVersion -ne $t.taskFormatVersion -or $m.ruleVersion -cne $t.ruleVersion){throw '材料与技能版本不兼容，请更新视频出题技能。'}
 foreach($pair in @(@('manifest','input/manifest.json'),@('cues','input/cues.json'),@('raw','input/原始字幕.srt'),@('reading','input/字幕.srt'))){if((Hash (Join-Path $dir $pair[1])) -cne $lock.($pair[0])){throw '材料完整性检查未通过。'}}
 @{taskDir=$dir;manifestPath="$dir/input/manifest.json";outputFilename=$m.outputFilename;job=$task}|ConvertTo-Json -Compress
 exit 0
}
if($TaskDir){
 $dir=(Resolve-Path -LiteralPath $TaskDir).Path
 $Job=(Read-Json "$dir/input/manifest.json").job
}else{
 if(!$Job){throw '请提供本次任务目录。'}
 $dir=Join-Path $Root ('待出题/'+$Job)
}
if($Job -notmatch '^v[1-9]\d*-[a-f0-9]{10}$'){throw '任务编号无效。'}
if(!(Test-Path "$dir/input/manifest.json")){throw '找不到任务输入，请选择正确工作包。'}
if($Action -eq 'Status'){Read-Json "$dir/state.json";exit 0}
$errors=New-Object 'System.Collections.Generic.List[string]'
function Need($Condition,$Message){if(!$Condition){$errors.Add($Message)}}
function Keys($Object,$Allowed,$Where){foreach($p in $Object.PSObject.Properties.Name){Need ($p -in $Allowed) "$Where 含未定义字段：$p"}}
try{
 $lock=Read-Json "$dir/input-lock.json"
 Need ((Hash "$dir/input/manifest.json") -eq $lock.manifest) '输入信息被修改，请重新创建任务。'
 Need ((Hash "$dir/input/cues.json") -eq $lock.cues) '字幕时间表被修改。'
 Need ((Hash "$dir/input/原始字幕.srt") -eq $lock.raw) '原始字幕被修改。'
 Need ((Hash "$dir/input/字幕.srt") -eq $lock.reading) '阅读字幕被修改。'
 if($errors.Count){throw '输入完整性检查未通过。'}
 $m=Read-Json "$dir/input/manifest.json"
 $toolkit=Read-Json "$Root/toolkit.json"
 if($m.requiredToolkitVersion -cnotin @('0.5',$toolkit.toolkitVersion) -or $m.taskFormatVersion -ne $toolkit.taskFormatVersion -or $m.ruleVersion -cne $toolkit.ruleVersion){throw '材料与技能版本不兼容，请更新视频出题技能。'}
 $filename=$m.outputFilename
 if($filename -isnot [string] -or $filename.Length -gt 180 -or $filename -cnotmatch '^题库-[^<>:"/\\|?*\x00-\x1f]+\.json$' -or !$filename.EndsWith("-$Job.json")){throw '题库文件名无效，请重新下载出题材料。'}
 $draftPath=Join-Path "$dir/output" $filename
 if(!(Test-Path -LiteralPath $draftPath)){throw "尚未生成 $filename，请让AI按任务中指定的文件名保存。"}
 if((Get-Item -LiteralPath $draftPath).Length -gt 900KB){throw '题库文件超过900KB。'}
 $d=Read-Json $draftPath;$cues=Read-Json "$dir/input/cues.json"
 Keys $d @('schemaVersion','batchId','ruleVersion','demo','status','items') '题库'
 foreach($f in @('schemaVersion','batchId','ruleVersion','demo','status')){Need (($d.$f|ConvertTo-Json -Compress) -ceq ($m.deliveryTemplate.$f|ConvertTo-Json -Compress)) "题库元信息不匹配：$f"}
 Need ($d.items -is [array] -and $d.items.Count -eq 1) '本版本每个文件只能有1条视频。'
 $v=$d.items[0];$expected=$m.deliveryTemplate.items[0]
 Keys $v @('videoId','materialId','videoTitle','durationSeconds','expectedRevision','sourceRevision','sourceDigest','questions') '视频'
 foreach($f in @('videoId','materialId','videoTitle','durationSeconds','expectedRevision','sourceRevision','sourceDigest')){Need (($v.$f|ConvertTo-Json -Compress) -ceq ($expected.$f|ConvertTo-Json -Compress)) "视频对应关系不匹配：$f"}
 Need ($v.questions -is [array] -and $v.questions.Count -ge 3 -and $v.questions.Count -le 6) '必须有3到6道题。'
 $ids=@();$prompts=@()
 foreach($q in $v.questions){
  $label='题目 '+$q.id
  Need ($q.id -is [string] -and $q.id -cmatch '^[A-Za-z0-9_-]{1,64}$' -and $q.id -cnotin $ids) "$label 编号无效或重复";$ids+= $q.id
  Need ($q.prompt -is [string] -and $q.prompt.Trim().Length -gt 0 -and $q.prompt.Length -le 60 -and (Compact $q.prompt) -cnotin $prompts) "$label 题干为空、重复或超过60字";$prompts+=Compact $q.prompt
  Need ($q.explanation -is [string] -and $q.explanation.Trim().Length -gt 0 -and $q.explanation.Length -le 2000) "$label 缺解析或解析过长"
  Need ($q.type -cin @('single','text')) "$label 只允许单选或填空"
  Need ($q.answers -is [array] -and $q.answers.Count -ge 1 -and $q.answers.Count -le 20) "$label 答案必须是数组"
  if($q.type -eq 'single'){
   Keys $q @('id','type','prompt','options','answers','explanation','evidence','distractorReasons') $label
   Need ($q.options -is [array] -and $q.options.Count -ge 2 -and $q.options.Count -le 10) "$label 须有2至10个选项对象，默认4个"
   $oids=@();$texts=@()
   foreach($o in $q.options){
    Need ($o -is [pscustomobject]) "$label 选项必须是id/text对象"
    Keys $o @('id','text') $label
    Need ($o.id -is [string] -and $o.id -cmatch '^[A-Za-z0-9_-]{1,64}$' -and $o.id -cnotin $oids) "$label 选项编号无效或重复";$oids+=$o.id
    Need ($o.text -is [string] -and $o.text.Trim().Length -gt 0 -and $o.text.Length -le 25 -and (Compact $o.text) -cnotin $texts) "$label 选项为空、过长或重复";$texts+=Compact $o.text
   }
   Need ($q.answers.Count -eq 1 -and $q.answers[0] -cin $oids) "$label 单选答案必须为唯一选项ID"
   foreach($id in $oids){if($id -cnotin $q.answers){Need ($q.distractorReasons.$id -is [string] -and $q.distractorReasons.$id.Trim().Length -gt 0) "$label 缺少选项 $id 排除依据"}}
  }else{
   Keys $q @('id','type','prompt','answers','caseSensitive','explanation','evidence') $label
   Need ($q.caseSensitive -is [bool] -and !$q.caseSensitive) "$label 填空caseSensitive须为false"
   Need ([regex]::Matches([string]$q.prompt,'(?<!_)____(?!_)').Count -eq 1) "$label 只留一个四下划线空位"
   foreach($a in $q.answers){Need ($a -is [string] -and $a.Trim().Length -ge 2 -and $a.Trim().Length -le 8) "$label 填空答案应为2到8字"}
  }
  $e=$q.evidence;Keys $e @('startSeconds','endSeconds','quote') "$label 证据"
  $numeric=($e.startSeconds -is [ValueType] -and $e.startSeconds -isnot [bool] -and $e.endSeconds -is [ValueType] -and $e.endSeconds -isnot [bool])
  Need ($numeric -and $e.startSeconds -ge 0 -and $e.startSeconds -lt $e.endSeconds -and $e.endSeconds -le $m.evidenceLimitSeconds) "$label 证据时间超范围或无效"
  Need ($e.quote -is [string] -and $e.quote.Trim().Length -gt 0 -and $e.quote.Length -le 2000) "$label 缺少原文引用"
  if($numeric -and $e.quote){$span=($cues|Where-Object{$_.startSeconds -ge ($e.startSeconds-0.002) -and $_.endSeconds -le ($e.endSeconds+0.002)}|ForEach-Object{$_.text}) -join ' ';Need ((Compact $span).Contains((Compact $e.quote))) "$label 引用不在所填时间段原文中"}
 }
 Need (Test-Path "$dir/output/review.md") '缺少review.md人工审核清单。'
}catch{$errors.Add($_.Exception.Message)}
$status=if($errors.Count){'BLOCKED'}else{'NEEDS_REVIEW'}
$report=@{status=$status;job=$Job;checkedAt=[DateTime]::UtcNow.ToString('o');errors=@($errors.ToArray());contentApproval=$false}
Save-Json "$dir/output/check.json" $report
Save-Json "$dir/state.json" $report
if($status -eq 'NEEDS_REVIEW'){Write-Output 'PASS: 文件校验通过，等待人工回听和内容审核。';exit 0}
Write-Output ($errors -join "`n");exit 2
