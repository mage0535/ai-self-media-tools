"""Offline editorial prompts. Links document a method, never a claim of current popularity."""

from __future__ import annotations

_HELP = "https://help.openai.com/en/articles/"
_ACCURACY = _HELP + "8313428-does-chatgpt-tell-the-truth"
_FILES = _HELP + "8555545-uploading-files-audio-and-videos-to-chatgpt"
_DATA = _HELP + "8437071-data-analysis-with-chatgpt"
_SEARCH = _HELP + "9237897-searching-the-web-with-chatgpt"
_PROMPT = _HELP + "4936848-how-do-i-create-a-good-prompt-for-an-ai-model"
_PROJECT = _HELP + "10169521-projects-in-chatgpt"
_WPS = "https://365.wps.cn/content/9b5152ea7ac5498cb858c132d655ec37.html"
_MS = "https://learn.microsoft.com/zh-cn/windows/powertoys/"
_APPLE = "https://support.apple.com/zh-cn/"
_PETS = "https://www.aspca.org/pet-care/"
_CAT = _PETS + "cat-care/general-cat-care"
_TRAVEL = _PETS + "general-pet-care/travel-safety-tips"
_EMERGENCY = _PETS + "general-pet-care/disaster-preparedness"
_FOOD = _PETS + "aspca-poison-control/people-foods-avoid-feeding-your-pets"
_RAIL = "https://www.beijing.gov.cn/fuwu/bmfw/sy/jrts/202604/t20260408_4576693.html"
_BOARDING = "https://www.shqp.gov.cn/shqp/shms/20240131/1157325.html"
_HOLIDAY = (12, 1, 2)

# Each family has its own reference. The two hooks are independent edits for the same idea.
_OFFICE = (
    ("周报", _ACCURACY, (), (
        ("AI 周报把计划写成完成，怎么核对？", "这事真做完了？", "动词核对了吗？"),
        ("AI 周报把同一件事算了两次，怎么查？", "进度翻倍了吗？", "怎么抓重复项？"),
        ("AI 漏掉了延期原因，怎样补回周报？", "延期理由去哪了？", "延期原话在哪？"),
    )),
    ("会议", _FILES, (), (
        ("怎么让 AI 把会议提议和决定分开？", "提议就算定了？", "哪句才是决定？"),
        ("AI 会议纪要里谁负责，怎么核实？", "谁来跟这件事？", "谁说了我来做？"),
        ("AI 把例会日期当成交付日，怎么纠正？", "交付日期对吗？", "日期旁写了什么？"),
    )),
    ("引用", _ACCURACY, (), (
        ("怎么核对 AI 给出的引文有没有被改写？", "这是原话吗？", "原文怎么说？"),
        ("AI 推荐的报告找不到原文，该怎么查？", "报告真存在吗？", "出处在哪查？"),
        ("AI 给出两个不同答案，怎么核验数字？", "两个数信哪个？", "原表用了哪个数？"),
    )),
    ("报销", _DATA, (), (
        ("怎么让 AI 按项目拆分报销清单？", "这笔钱算哪组？", "按项目怎么拆？"),
        ("AI 算出的报销总额，怎么核对退款项？", "退款也算支出？", "正负号对吗？"),
        ("报销表里有空行，怎么查 AI 是否漏算？", "少算了一笔吗？", "分段小计对吗？"),
    )),
    ("合同", _WPS, (), (
        ("用 AI 比对模拟合同，怎样找出改过的付款日期？", "付款日改了？", "两版差在哪？"),
        ("AI 标出的续约条件，怎么回到合同原文核对？", "到期就结束吗？", "续约条件在哪？"),
        ("AI 合同审查意见怎么整理给法务复核？", "建议都能照抄吗？", "怎么给法务标疑点？"),
    )),
    ("长文", _FILES, (), (
        ("AI 读完 PDF 后，怎么核对表格里的单位？", "数字差了几倍？", "表头写的什么？"),
        ("PDF 的例外条件被 AI 漏掉了怎么办？", "人人都适用吗？", "例外写在哪？"),
        ("怎样让 AI 比较两份 PDF 的目录变化？", "新版少了哪章？", "新版目录怎么对？"),
    )),
    ("搜索", _SEARCH, (), (
        ("AI 给出的办事时间怎么查是不是旧的？", "今天还适用吗？", "哪天更新的？"),
        ("怎样核对 AI 搜到的通知适用哪个地区？", "本地能照用吗？", "谁发的通知？"),
        ("AI 搜索结果很多，怎么找最早的出处？", "都是转载吗？", "最初是谁发的？"),
    )),
    ("邮件", _PROMPT, (), (
        ("AI 写的催办邮件太生硬，怎样说清语气？", "像在下命令吗？", "邮件发给谁？"),
        ("AI 邮件开头太长，怎么先说需要对方做什么？", "读完要做什么？", "请求能放前面吗？"),
        ("怎么让 AI 给同一封邮件拟两种具体标题？", "标题又叫通知？", "谁要做什么？"),
    )),
    ("图表", _DATA, (), (
        ("怎么让 AI 用折线图展示每周订单变化？", "哪周开始下滑？", "时间排对了吗？"),
        ("AI 图表里的百分比，怎样核实分母？", "占的是哪一份？", "总数取哪一行？"),
        ("AI 做的柱状图顺序乱了，怎么按数量排？", "哪项排第一？", "按哪列排大小？"),
    )),
    ("项目资料", _PROJECT, (), (
        ("怎样把同一项目的 AI 对话集中整理？", "上次聊到哪了？", "旧对话怎么归组？"),
        ("怎么给不同项目的 AI 设置不同写作要求？", "两份稿子串味了？", "项目说明怎么分？"),
        ("遇到过期材料，怎样更新 AI 项目的参考文件？", "还在用旧方案？", "文件更新了吗？"),
    )),
    ("问法", _PROMPT, (), (
        ("AI 给的步骤太笼统，怎样问出具体操作？", "第一步点哪里？", "哪一步卡住了？"),
        ("怎样让 AI 用新人听得懂的话解释工作术语？", "这词听不懂？", "能举个例子吗？"),
        ("AI 回答跑题，怎么只改一个要求做对比？", "到底哪句有用？", "只改一处会怎样？"),
    )),
    ("清单", _DATA, (), (
        ("AI 合并采购清单前，怎么统一表头？", "同物用了两种名？", "两列同名吗？"),
        ("怎么让 AI 列出清单里缺数量的行？", "空格代表零吗？", "空白行在哪？"),
        ("怎么用 AI 检查库存表里异常大的数量？", "怎么多出一位数？", "最大的一项是谁？"),
    )),
    ("汇报", _FILES, (), (
        ("怎么用 AI 从长报告里挑出待确认的问题？", "还有哪些没定？", "还有谁没确认？"),
        ("怎样让 AI 把汇报材料按听众关心的问题分类？", "听众想听什么？", "听众最怕漏什么？"),
        ("AI 概括的汇报结论怎么和正文核对？", "结论有依据吗？", "原文哪句能证明？"),
    )),
    ("资料归档", _HELP + "10056348-finding-your-chats-projects-and-files-in-chatgpt", (), (
        ("AI 对话太多，怎样用旧句子找回资料？", "旧对话去哪了？", "记得哪句原话？"),
        ("AI 项目列表太长，如何定位之前的项目？", "还在往下翻吗？", "按项目怎么找？"),
        ("怎样找回之前交给 AI 的表格文件？", "表格还在吗？", "文件列表在哪？"),
    )),
    ("数据复核", _DATA, (), (
        ("AI 算的平均值偏高，怎样查异常项？", "平均数靠谱吗？", "最大一笔是多少？"),
        ("AI 导出的统计表怎么复核分组结果？", "分组加起来对吗？", "加回去一样吗？"),
        ("怎么让 AI 先说明计算步骤再交结果？", "这数字怎么算的？", "第一步怎么算？"),
    )),
    ("工作交接", _PROMPT, (), (
        ("交接事项太多，怎样让 AI 按轻重缓急分组？", "接手先做哪件？", "按什么排顺序？"),
        ("怎样让 AI 给新人写一份交接问答？", "新人会问什么？", "能用问答交接吗？"),
        ("AI 写的交接步骤缺了前提，怎么补全？", "第一步就卡住？", "开工前要备什么？"),
    )),
    ("年终总结", _ACCURACY, (11, 12, 1), (
        ("AI 写年终总结，怎样核对去年的数据有没有混进来？", "去年的数也算了？", "统计从哪天起？"),
        ("AI 把团队业绩算给个人，年终总结怎么复核？", "这是谁的成绩？", "谁做了哪部分？"),
        ("年终总结里 AI 写的增长幅度怎样核验？", "真的增长了吗？", "两年比的是什么？"),
    )),
)

_TOOLS = (
    ("批量改名", _MS + "powerrename", (), (
        ("一堆照片怎么用开源工具批量改名？", "还在逐张改名？", "整组怎么选？"),
        ("批量改文件名之前，怎么预览改动？", "怕把名字改乱？", "预览能看出啥？"),
        ("开源改名工具怎么只替换文件名里的日期？", "日期写错了吗？", "能先试一个吗？"),
    )),
    ("图片缩放", _MS + "image-resizer", (), (
        ("怎么用开源工具把多张图片统一宽度？", "图片宽窄不一？", "右键怎么选尺寸？"),
        ("批量缩小照片时怎样保留原图？", "原图会被盖掉吗？", "副本在哪存？"),
        ("开源缩图工具怎样设置常用尺寸？", "每次都要输宽度？", "常用尺寸怎么存？"),
    )),
    ("窗口布局", _MS + "fancyzones", (), (
        ("左右两份材料怎么用开源工具并排核对？", "总要切换窗口？", "屏幕怎么分？"),
        ("宽屏怎么划出一块固定的笔记区？", "笔记总被挡住？", "空出右侧怎么做？"),
        ("开源分屏工具怎么给两台显示器分别排版？", "双屏怎么摆？", "要改哪块屏幕？"),
    )),
    ("屏幕取色", _MS + "color-picker", (), (
        ("开源取色工具怎么复制图片上的颜色？", "同样的蓝怎么找？", "能从图片取色吗？"),
        ("取色时光标总偏，怎样放大再选？", "取到旁边颜色了？", "边缘怎么放大？"),
        ("昨天用的颜色忘了，怎么查取色历史？", "色号又找不到了？", "历史颜色在哪？"),
    )),
    ("鼠标定位", _MS + "mouse-utilities", (), (
        ("双屏找不到鼠标，开源工具怎么快速定位？", "鼠标去哪了？", "哪个键能找指针？"),
        ("录屏时怎么看清鼠标点了哪里？", "刚才点了哪儿？", "怎么标出点击？"),
        ("表格太宽总看串行，怎样让鼠标显示十字线？", "又看错行了吗？", "十字线怎么开？"),
    )),
    ("粘贴", _MS + "advanced-paste", (), (
        ("网页文字粘到文档总变色，怎么只贴文字？", "格式又乱了？", "怎样只贴文字？"),
        ("开源粘贴工具怎么从截图里取出文字？", "图片里的字能抄吗？", "截图能变文字吗？"),
        ("复制好几段后，怎么找回前一段剪贴内容？", "上一段还在吗？", "剪贴历史在哪？"),
    )),
    ("按键替换", _MS + "keyboard-manager", (), (
        ("键盘一个键失灵，怎么临时换到闲置键？", "坏了一个键？", "哪个键能代替？"),
        ("常用快捷键太难按，怎么用开源工具换个组合？", "总按错快捷键？", "组合键怎么换？"),
        ("怎么让改过的快捷键只对一个软件生效？", "别的软件也变了？", "怎样限定应用？"),
    )),
    ("文件占用", _MS + "file-locksmith", (), (
        ("文件一直显示占用，怎么查哪个软件开着它？", "文件关不掉吗？", "谁在用这个文件？"),
        ("整个文件夹都改不了名，怎么找被占用的文件？", "文件夹改不了名？", "哪个文件还开着？"),
        ("关掉程序后怎样刷新文件占用结果？", "到底释放了吗？", "刷新后还有谁？"),
    )),
    ("工具预览", _MS + "peek", (), (
        ("同名文件一大堆，怎么不打开软件先预览？", "哪个才是终稿？", "能直接预览吗？"),
        ("怎么用开源工具连续预览同一文件夹的照片？", "逐张打开太慢？", "方向键能翻页吗？"),
        ("预览窗口每次都遮住列表，怎样固定位置？", "文件名看不见了？", "窗口怎么固定？"),
    )),
    ("窗口置顶", _MS + "always-on-top", (), (
        ("开源工具怎么让计算器一直浮在表格上方？", "计算器又藏起来了？", "怎么让它置顶？"),
        ("同时打开很多窗口，怎样认出哪个被置顶？", "哪个窗口固定了？", "边框有什么不同？"),
        ("如何防止给不需要的应用误开置顶？", "总会误按置顶？", "哪些应用要排除？"),
    )),
    ("屏幕测量", _MS + "screen-ruler", (), (
        ("不用截图，怎么用开源标尺量网页图片大小？", "这张图多大？", "怎么框出尺寸？"),
        ("海报上的两块留白一样宽吗？怎么量间距？", "两边真的齐吗？", "水平间距怎么量？"),
        ("屏幕标尺认错图片边缘，怎么调灵敏度？", "边界量偏了吗？", "怎样调灵敏度？"),
    )),
    ("工作区", _MS + "workspaces", (), (
        ("电脑开机后怎样一次打开常用办公软件？", "每天都得重开？", "布局怎么保存？"),
        ("换了显示器，怎样更新开源工具保存的布局？", "窗口跑偏了吗？", "换屏怎么重排？"),
        ("做演示和写稿用不同软件，怎样分开保存桌面布局？", "两套桌面怎么换？", "能各存一套吗？"),
    )),
    ("文档排版", "https://github.com/pdfarranger/pdfarranger", (), (
        ("怎样用开源工具合并两份 PDF 并调整页序？", "页码接不上？", "拖动能换页吗？"),
        ("扫描件中只有一页倒了，怎样单独转正？", "这页怎么倒了？", "怎么只转一页？"),
        ("开源 PDF 工具怎样裁掉扫描件四周黑边？", "黑边影响阅读？", "黑边怎么裁？"),
    )),
    ("跨设备传文件", "https://github.com/localsend/localsend", (), (
        ("不走网盘，手机照片怎么传到电脑？", "原图怎么传？", "怎么直接传原图？"),
        ("开源传文件工具找不到另一台设备，先查什么？", "设备不见了？", "连的同一张网吗？"),
        ("没有数据线，不同系统的手机怎么互传文件？", "换系统就传不了？", "不同手机怎么传？"),
    )),
    ("截图标注", "https://github.com/ShareX/ShareX", (), (
        ("开源截图工具怎样遮住图片上的私人信息？", "截图能直接发吗？", "哪些地方要遮挡？"),
        ("操作截图里的按钮太小，怎么局部放大？", "按钮看不清？", "能放大一小块吗？"),
        ("教家人用软件，怎么给截图上的操作顺序编号？", "先点哪一个？", "数字标在哪？"),
    )),
    ("屏幕截图", "https://github.com/ShareX/ShareX", (), (
        ("怎么用开源截图工具只截一个窗口？", "桌面也被截进来？", "能只截窗口吗？"),
        ("想保存网页长图，怎么用滚动截图？", "一屏装不下？", "长图怎么截？"),
        ("教程截图怎样给操作步骤加箭头？", "不知道该点哪里？", "箭头加在哪？"),
    )),
)

_LIFE = (
    ("手机备份", _APPLE + "108366", (), (
        ("换手机前怎么查看上一次备份时间？", "真的备份了吗？", "上次备份是哪天？"),
        ("出门前怎样手动备份手机资料？", "出发前做什么？", "出门前怎么备份？"),
        ("手机自动备份一直没更新，先检查什么？", "备份为何没动？", "连上电源了吗？"),
    )),
    ("照片整理", _APPLE + "104967", (), (
        ("手机相册里怎么合并重复照片？", "一样的图存几份？", "重复项在哪里？"),
        ("手机误删的照片怎么在相册里找回来？", "刚删的图还在吗？", "最近删除在哪？"),
        ("清理手机照片前怎么确认其他设备会不会一起删？", "平板也会跟着删？", "同步开了吗？"),
    )),
    ("扫描", _APPLE + "108963", (), (
        ("怎么把多页纸质说明书扫成一份手机文档？", "一页一个文件？", "能合成一份吗？"),
        ("手机扫描时总把桌面也拍进去，怎么调边框？", "纸边怎么歪了？", "四角对齐了吗？"),
        ("手机扫描的文稿怎么直接签上名字？", "还要打印签字吗？", "怎样直接签名？"),
    )),
    ("家庭分工", _APPLE + "105124", (), (
        ("家人总买重复的菜，怎么共享手机购物清单？", "又买了两份？", "全家能共用吗？"),
        ("家务清单里怎么写清哪件事归谁做？", "今天谁倒垃圾？", "任务怎么分？"),
        ("共享清单改了很多次，怎么调整手机通知？", "提醒响个不停？", "怎样减少通知？"),
    )),
    ("日常提醒", _APPLE + "102484", (), (
        ("每月都忘记交费，怎么设重复提醒？", "又忘记交费了？", "能每月提醒吗？"),
        ("总到家才想起买菜，怎么用手机按地点提醒？", "又错过超市了？", "能到店提醒吗？"),
        ("旅行清单太长，如何把行李分成小任务？", "行李总少一件？", "按箱子怎么分？"),
    )),
    ("整理清单", _APPLE + "119953", (), (
        ("日常待办太乱，怎样按截止时间排序？", "哪件事最紧急？", "到期日怎么排？"),
        ("手机提醒事项里怎样把同类清单放在一起？", "清单太多了吗？", "列表怎样分组？"),
        ("每次出行都要重写清单，怎么存成模板？", "又要重写一遍？", "模板在哪保存？"),
    )),
    ("手机容量", _APPLE + "108429", (), (
        ("手机空间快满了，怎么找最占地方的应用？", "空间去哪了？", "哪个最占地方？"),
        ("手机卸载和删除应用有什么区别？", "资料也会丢吗？", "两个按钮差在哪？"),
        ("手机空间不够，怎样查看系统建议的清理项目？", "先从哪里清理？", "清理建议在哪？"),
    )),
    ("云空间", _APPLE + "102670", (), (
        ("买了云空间，为什么手机还是装不下新应用？", "扩容没效果吗？", "手机还剩多少？"),
        ("手机明明还有空位，为什么云端却提示已满？", "哪个空间满了？", "云端用了多少？"),
        ("换手机前如何分开查看本机和云端剩余容量？", "剩多少才够用？", "两个数字怎么看？"),
    )),
    ("设备定位", _APPLE + "104978", (), (
        ("蓝牙耳机在家找不到，怎么让它发出声音？", "耳机藏哪儿了？", "怎么让它响？"),
        ("出门丢了手机，怎样在地图上找最后的位置？", "手机落在哪了？", "上次在哪出现？"),
        ("手机定位显示离线，怎样设置找到时提醒？", "离线还能找吗？", "找到了能提醒吗？"),
    )),
    ("拍照标记", _APPLE + "119875", (), (
        ("拍下的停车位置怎样加箭头方便找车？", "车停哪排了？", "怎么加个箭头？"),
        ("家电型号字太小，怎样在手机照片上圈出重点？", "型号在哪里？", "哪行要圈起来？"),
        ("装修照片怎么直接加上尺寸文字？", "尺寸还记得吗？", "照片上怎么写？"),
    )),
    ("提取文字", _APPLE + "guide/iphone/iph653f28965/ios", (), (
        ("纸质菜谱怎么扫成手机里能改的文字？", "还在抄菜谱吗？", "镜头能读字吗？"),
        ("说明书太长，怎么只扫需要的一段文字？", "只想抄一小段？", "能只选几行吗？"),
        ("纸质活动通知怎么同时保留原图和文字？", "原件还是文字？", "两种扫描差在哪？"),
    )),
    ("拍摄构图", _APPLE + "guide/iphone/-iph3dc593597/ios", (), (
        ("手机拍风景总是歪，怎样打开水平辅助线？", "地平线又歪了？", "水平线怎么开？"),
        ("手机拍合照时怎样用网格留出边距？", "边上的人被裁了？", "两边留够了吗？"),
        ("合照没人按快门，怎么用手机定时拍摄？", "拍照的人总缺席？", "倒计时怎么开？"),
    )),
    ("车票候补", "https://www.beijing.gov.cn/fuwu/bmfw/sy/jrts/202604/t20260430_4629701.html", (), (
        ("火车票刚开售就要候补，怎么回事？", "刚开售就没票？", "从哪站上车？"),
        ("出行日期灵活，怎么把不同车次加入候补清单？", "只等一趟车吗？", "能多选车次吗？"),
        ("买到合适的车票后，其他候补订单怎么处理？", "候补还在排队？", "还有几单没撤？"),
    )),
    ("乘机行李", "https://www.caac.gov.cn/XWZX/MHYW/202506/t20250626_227805.html", (), (
        ("坐国内航班前，怎么核对充电宝上的认证标识？", "充电宝能带吗？", "标识在哪里？"),
        ("充电宝标识磨花了，乘机前该核实什么？", "字迹还能看清吗？", "标识看得清吗？"),
        ("充电宝有认证标志，为什么出行前还要核对召回批次？", "有标就够了吗？", "批次查过了吗？"),
    )),
    ("手机运行", _APPLE + "102598", (), (
        ("手机突然变慢，怎样分辨是网络还是应用卡住？", "网络慢还是卡？", "换个应用还慢吗？"),
        ("手机应用没反应，怎么只重启它？", "整个手机要重启？", "怎么单独重开？"),
        ("天太冷手机变慢时，先检查哪些使用环境？", "天冷也会卡吗？", "周围温度多低？"),
    )),
    ("提醒附件", _APPLE + "102484", (), (
        ("网购退货怕忘步骤，怎么给提醒加备注？", "退货要带什么？", "备注写在哪？"),
        ("修家电时找不到型号，怎么把照片加到提醒里？", "型号记得住吗？", "提醒能带照片吗？"),
        ("预约后怕找不到网页，怎样给提醒附上链接？", "预约页面在哪？", "提醒能打开网页吗？"),
    )),
    ("春运候补", "https://www.beijing.gov.cn/fuwu/bmfw/sy/jrts/202604/t20260430_4629701.html", _HOLIDAY, (
        ("春节返乡等候补，怎么查车票兑现通知？", "票补上了吗？", "通知发到哪？"),
    )),
)

_ANIMALS = (
    ("猫砂盆", _PETS + "cat-care/common-cat-behavior-issues/litter-box-problems", (), (
        ("猫砂盆一直放在洗衣机旁边合适吗？", "猫怕这里的声音？", "周围吵不吵？"),
        ("多猫家庭怎么规划猫砂盆的位置？", "猫咪也会排队？", "进出方便吗？"),
        ("老猫进出猫砂盆费劲，如何观察门槛高度？", "跨这一步难吗？", "门槛有多高？"),
    )),
    ("猫抓板", _PETS + "cat-care/common-cat-behavior-issues/destructive-scratching", (), (
        ("猫抓沙发不理抓板，摆放位置怎么选？", "怎么又抓沙发？", "它最常抓哪？"),
        ("平铺和竖放的猫抓板，怎么观察猫的偏好？", "猫喜欢哪种角度？", "它朝哪伸展？"),
        ("猫抓板刚换新就闲置，怎么比较新旧材质？", "旧抓板更受宠？", "摸起来一样吗？"),
    )),
    ("新猫到家", _CAT, (), (
        ("初次接猫回家，生活用品清单容易漏掉什么？", "接猫备齐了吗？", "还缺哪样用品？"),
        ("怎么给猫准备一个安静的休息角？", "猫总躲哪里？", "哪里更安静？"),
        ("照顾猫咪时，换水和洗碗怎样分开记录？", "水碗洗了吗？", "两项都做了吗？"),
    )),
    ("猫咪梳毛", _PETS + "cat-care/cat-grooming-tips", (), (
        ("短毛猫和长毛猫梳毛前怎样选工具？", "一把梳子够吗？", "毛发有多长？"),
        ("给猫梳毛时如何观察它是不是想离开？", "猫想停了吗？", "它在躲梳子吗？"),
        ("猫毛容易在哪些部位打结，怎样记录给专业人员看？", "长毛猫怎么查？", "哪块需要记录？"),
    )),
    ("狗狗外出", _PETS + "dog-care/dog-grooming-tips", (), (
        ("遛狗回来，怎样查看爪垫间有没有小石子？", "脚底粘了什么？", "趾缝干净吗？"),
        ("下雨后带狗回家，容易漏掉哪些清洁部位？", "只擦背就够吗？", "肚皮擦了吗？"),
        ("狗狗毛发容易缠在一起，梳理前先看哪里？", "毛发打结了吗？", "哪块最容易缠？"),
    )),
    ("宠物出行", _TRAVEL, (), (
        ("带宠物自驾前怎样核对出行箱大小？", "箱子合适吗？", "它能转身吗？"),
        ("狗狗第一次坐长途车，怎么提前熟悉短途行程？", "第一次就跑长途？", "先走一小段呢？"),
        ("宠物出行包里哪些日常用品最容易忘？", "狗碗带了吗？", "按天怎么打包？"),
    )),
    ("宠物寄养", _BOARDING, (), (
        ("选宠物寄养店时要当面核对哪些资质？", "寄养店靠谱吗？", "资料核实了吗？"),
        ("宠物寄养前怎样把喂食习惯写清楚？", "习惯交代清了吗？", "喂食习惯怎么写？"),
        ("狗狗寄养时的散步安排该怎么提前确认？", "一天出去几次？", "谁会陪它出门？"),
    )),
    ("宠物托运", _RAIL, (), (
        ("哪些高铁车次能托运宠物，去哪里查？", "这趟能带猫吗？", "车次有标记吗？"),
        ("宠物单独托运和同车托运怎么区分？", "主人必须同行吗？", "能单独托运吗？"),
        ("高铁宠物托运已预约，到站前还要核对哪些材料？", "预约完就行吗？", "证件过期了吗？"),
    )),
    ("有毒食物误区", _FOOD, (), (
        ("家里有猫狗，零食盘上的巧克力该怎么收好？", "零食放得够高吗？", "柜子能关紧吗？"),
        ("狗狗能分吃葡萄干面包吗，配料表该查什么？", "果干也要查吗？", "配料有葡萄干吗？"),
        ("剩菜里有洋葱，家有猫狗怎么避免误喂？", "剩菜给谁吃？", "餐盘收好了吗？"),
    )),
    ("疫苗记录", _PETS + "general-pet-care/vaccinations-your-pet", (), (
        ("领养的宠物疫苗记录不全，问兽医前整理什么？", "记录缺哪一页？", "上次是哪天？"),
        ("准备寄养时，怎么核对宠物疫苗证明？", "证明找齐了吗？", "寄养店要求什么？"),
        ("狗狗生活环境变了，和兽医讨论疫苗时该说明什么？", "常去哪些地方？", "平时常去哪儿？"),
    )),
    ("驱虫提醒", _PETS + "general-pet-care/fleas-and-ticks", (), (
        ("遛狗经过草地，回家后哪些位置容易漏看？", "耳朵后面看了吗？", "草丛回来查哪？"),
        ("猫狗同住，怎样防止拿错驱虫用品？", "猫狗能通用吗？", "包装上画的谁？"),
        ("给宠物咨询驱虫安排，怎样向兽医描述外出情况？", "去过哪些草地？", "要告诉兽医什么？"),
    )),
    ("宠物应急", _EMERGENCY, (), (
        ("家庭应急包里怎样给猫狗单独备一份用品？", "宠物也准备了吗？", "宠物用品放哪？"),
        ("搬家后狗狗身份牌上的信息更新了吗？", "还能联系上你吗？", "号码更新了吗？"),
        ("全家临时离开时怎么安排谁来接走宠物？", "谁能来接它？", "家人都知道吗？"),
    )),
    ("照看交接", "https://www.aspca.org/news/pet-sitter-safety-what-know-you-go", (), (
        ("请朋友照看猫咪，紧急联系人清单该怎么写？", "紧急时找谁？", "电话留齐了吗？"),
        ("请人上门照顾狗狗，第一次见面怎么交接？", "狗认得来人吗？", "能先见一面吗？"),
        ("请人照看猫咪，怎样留下日常习惯说明？", "照护表怎么写？", "几点吃饭玩耍？"),
    )),
    ("狗狗游戏", _PETS + "dog-care/canine-diy-enrichment", (), (
        ("雨天在家陪狗玩，怎样安排简单的找物游戏？", "下雨怎么玩？", "藏什么让它找？"),
        ("狗狗玩益智玩具时怎么观察难度合不合适？", "是不是太难了？", "怎样降低难度？"),
        ("给狗准备自制玩具前，哪些容易误吞的部分要先检查？", "这块能扯下吗？", "小零件牢固吗？"),
    )),
    ("乘车安全", _TRAVEL, (), (
        ("宠物乘车时，怎么确认出行箱不会滑动？", "急刹会滑动吗？", "箱子固定了吗？"),
        ("自驾中途停车休息，怎样安排人陪着宠物？", "下车谁陪它？", "怎么安排轮换？"),
        ("狗狗坐车喜欢探头，车窗旁有哪些隐患？", "探头很舒服吗？", "窗外安全吗？"),
    )),
    ("宠物避险", _EMERGENCY, (), (
        ("紧急撤离时怎么提前找能带宠物入住的地方？", "它能一起住吗？", "哪些住处要先问？"),
        ("宠物走失时，提前备好哪些照片方便辨认？", "这张看得清吗？", "特征拍全了吗？"),
        ("遇到突发情况，家里的宠物救援提示贴该写什么？", "屋里还有宠物吗？", "怎么注明数量？"),
    )),
    ("冬季保暖", _PETS + "general-pet-care/cold-weather-safety-tips", (11, 12, 1, 2), (
        ("冬天猫窝怎么避开冷风和冰凉地板？", "猫窝漏风吗？", "风从哪里来？"),
        ("雪天遛狗回来，怎样检查爪子上残留的融雪盐？", "脚上有盐吗？", "爪子擦净了吗？"),
    )),
    ("春节返乡", _RAIL, _HOLIDAY, (
        ("春节带宠物返乡，买到车票后还要查什么仓位？", "有票就能带宠物？", "仓位还有吗？"),
    )),
    ("春节寄养", _BOARDING, _HOLIDAY, (
        ("春节寄养宠物，怎样提前问清预订和接送时间？", "过年还有空位吗？", "哪天要接回？"),
    )),
    ("换季掉毛", _PETS + "dog-care/dog-grooming-tips", (3, 4, 5, 9, 10), (
        ("换季狗狗掉毛，怎样记录变化方便咨询兽医？", "掉毛变多了吗？", "和上次比怎样？"),
    )),
    ("夏季防暑", _PETS + "general-pet-care/hot-weather-safety-tips", (5, 6, 7, 8, 9), (
        ("夏天带狗散步前怎么找阴凉处和补水点？", "路上有树荫吗？", "沿路哪里能喝水？"),
    )),
)

# Paired with the three distinct scenarios under each family. No automatic translation at runtime.
_LIFE_EN = {
    "手机备份": (
        ("How can you check the last backup time on an iPhone?", "Is it backed up?", "When was the last one?"),
        ("How can you start an iPhone backup before a trip?", "Leaving soon?", "How to back up now?"),
        ("Why hasn't your automatic iPhone backup run?", "Backup stuck?", "Is Wi-Fi on?"),
    ),
    "照片整理": (
        ("How do you merge duplicate photos on an iPhone?", "Same photo twice?", "Where are the duplicates?"),
        ("Can you recover an accidentally deleted photo?", "Deleted the wrong photo?", "Where's Recently Deleted?"),
        ("Can you delete a photo on your phone without losing it on your tablet?", "Gone everywhere?", "Is syncing on?"),
    ),
    "扫描": (
        ("How can you scan a whole manual into one file?", "One file per page?", "How about one document?"),
        ("How do you keep the table out of a phone scan?", "Crooked scan?", "Can you move the corners?"),
        ("How do you sign a scan on your iPhone?", "Still printing forms?", "Can you sign on screen?"),
    ),
    "家庭分工": (
        ("How do you share a grocery list to avoid buying things twice?", "Double groceries again?", "Why not share one list?"),
        ("How do you assign household chores in Reminders?", "Whose turn is it?", "Who gets this task?"),
        ("How do you cut down notifications from a shared list?", "Too many alerts?", "Which alerts do you need?"),
    ),
    "日常提醒": (
        ("How can your phone remind you about a monthly bill?", "Missed a bill?", "Can it repeat monthly?"),
        ("How can you get a reminder near the grocery store?", "Forgot the groceries?", "Can arrival trigger it?"),
        ("How do you split a packing list into subtasks?", "Forgot something again?", "One bag at a time?"),
    ),
    "整理清单": (
        ("How do you sort reminders by their due dates?", "What's due first?", "What comes due first?"),
        ("How do you group related lists on your phone?", "Too many lists?", "How do you group lists?"),
        ("How can you save a packing list as a reusable template?", "Rewriting that list?", "Save a template."),
    ),
    "手机容量": (
        ("How do you find the largest apps on your iPhone?", "Storage full?", "Which app takes the most?"),
        ("Offload or delete an app? Which keeps your data?", "What happens to data?", "Which option keeps data?"),
        ("Where can you find storage recommendations on an iPhone?", "Need more space?", "Where are storage tips?"),
    ),
    "云空间": (
        ("Why won't more cloud storage let you install more apps?", "Still out of space?", "How much fits locally?"),
        ("Why is iCloud full when your phone has space?", "Which storage is full?", "What's stored online?"),
        ("How can you compare local and cloud storage before switching phones?", "Switching phones soon?", "How do they compare?"),
    ),
    "设备定位": (
        ("How can you make misplaced AirPods play a sound?", "Lost an earbud?", "Can they play a sound?"),
        ("Where can you see your missing phone's last location?", "Left your phone behind?", "Where was it last seen?"),
        ("How can you get notified when an offline device is found?", "Device offline?", "Can it alert you?"),
    ),
    "拍照标记": (
        ("How do you add a parking arrow to your photo?", "Where did you park?", "Where should you draw it?"),
        ("How can you circle the model number in a photo?", "Which number is it?", "Which line needs a circle?"),
        ("How do you add measurements to a room photo?", "Forgot the width?", "Can you write on photos?"),
    ),
    "提取文字": (
        ("How do you turn a printed recipe into editable text?", "Typing every ingredient?", "Can the camera read it?"),
        ("How do you scan one paragraph from a printed manual?", "Need one paragraph?", "How about just one line?"),
        ("How can you keep both a scan and editable notes?", "Text or image?", "Need both versions?"),
    ),
    "拍摄构图": (
        ("How can you keep a horizon level in phone photos?", "Crooked horizon?", "Where's the level?"),
        ("How do grid lines help frame a group photo?", "Someone cut off?", "How much room is left?"),
        ("How can everyone get into a group photo?", "Missing the photographer?", "Why not set a timer?"),
    ),
    "车票候补": (
        ("Why can train tickets in China open straight to a waitlist?", "Sold out already?", "Which station comes first?"),
        ("How can you waitlist different trains on China's rail app?", "Flexible travel dates?", "Why not add more trains?"),
        ("How can you check other waitlists after getting a train ticket in China?", "Already got tickets?", "Any requests still open?"),
    ),
    "乘机行李": (
        ("How do you check power bank markings for domestic flights in China?", "Packing a power bank?", "Where is the mark?"),
        ("Faded power bank label? What to check before a domestic flight in China", "Faded power bank label?", "Can you read the label?"),
        ("Why check power bank recalls before a domestic flight in China?", "Marking looks right?", "Is your batch affected?"),
    ),
    "手机运行": (
        ("Phone or network? How to tell what is slowing you down", "Phone or network?", "Are other apps slow?"),
        ("How do you restart just one frozen app?", "App frozen?", "Can you restart one app?"),
        ("Why can a phone slow down in cold weather?", "Slower in winter?", "How cold is it?"),
    ),
    "提醒附件": (
        ("How do you add return instructions to an iPhone reminder?", "Returning an order?", "What goes in the notes?"),
        ("How do you attach a model number photo to a repair reminder?", "Which model is it?", "Can you add a photo?"),
        ("How can you save a booking link in a reminder?", "Lost the booking page?", "Can a reminder open it?"),
    ),
    "春运候补": (
        ("How can you check Chinese New Year train waitlist notifications?", "Did tickets come through?", "How will you get notified?"),
    ),
}


def catalog(month: int) -> list[dict]:
    """Return fresh records for the caller's local calendar month without fetching or writing."""
    if type(month) is not int or not 1 <= month <= 12:
        raise ValueError("invalid_calendar_month")
    rows = []
    for lane, groups in (("enterprise_admin_ai", _OFFICE), ("opensource_automation", _TOOLS),
                         ("manufacturing_ai", _LIFE), ("douyin_pet", _ANIMALS)):
        for family, url, months, entries in groups:
            if months and month not in months:
                continue
            for index, (topic, hook_a, hook_b) in enumerate(entries):
                row = dict(lane=lane, source="evergreen", family=family, topic=topic, url=url,
                           hooks=[hook_a, hook_b], seasonal=bool(months), months=list(months),
                           source_name=url.split("/")[2])
                if lane == "manufacturing_ai":
                    english, a, b = _LIFE_EN[family][index]
                    row.update(topic_en=english, hooks_en=[a, b])
                rows.append(row)
    return rows
