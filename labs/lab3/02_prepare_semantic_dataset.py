from pathlib import Path
import json
from collections import Counter

DATA_DIR=Path('./data'); DATA_DIR.mkdir(parents=True, exist_ok=True)
CASES = [
    {
        "query_id": "q001",
        "domain": "account",
        "topic": "password_reset",
        "query": "我忘记登录密码了，应该怎么办？",
        "gold_primary": "忘记账户密码后，可以通过绑定手机号完成身份验证并重新设置密码。",
        "gold_paraphrase": "如果无法想起登录口令，可在登录页面选择找回密码，验证手机后设置新的口令。",
        "hard_negative": "登录密码至少需要8位字符，建议同时包含字母、数字或特殊符号。",
        "topic_negative": "连续多次输入错误密码后，账户可能会被暂时锁定。",
        "easy_negative": "用户可以在个人资料页面上传新的头像图片。"
    },
    {
        "query_id": "q002",
        "domain": "account",
        "topic": "account_unlock",
        "query": "密码输错太多次，账号被锁了怎么恢复？",
        "gold_primary": "账户因多次输入错误密码被锁定后，可以等待自动解锁或通过身份验证申请恢复。",
        "gold_paraphrase": "如果登录失败次数过多导致账号冻结，请完成手机或邮箱验证后解除锁定。",
        "hard_negative": "为了防止账号被盗，系统会记录连续输入错误密码的次数。",
        "topic_negative": "忘记账户密码时，可以通过绑定手机号重新设置新的密码。",
        "easy_negative": "通知消息可以在设置页面中关闭声音提醒。"
    },
    {
        "query_id": "q003",
        "domain": "shopping",
        "topic": "return_product",
        "query": "刚收到的商品不想要了，怎么申请退货？",
        "gold_primary": "符合退货条件的商品可在订单详情中点击申请售后，并选择退货退款。",
        "gold_paraphrase": "如果收到商品后决定不要，可以进入对应订单提交退货申请，并按提示寄回商品。",
        "hard_negative": "商品退回仓库并完成检查后，退款通常会原路返回支付账户。",
        "topic_negative": "订单发货之前可以尝试在订单页面申请取消购买。",
        "easy_negative": "会员积分可以兑换部分优惠券。"
    },
    {
        "query_id": "q004",
        "domain": "shopping",
        "topic": "refund_status",
        "query": "退货已经寄回去了，为什么钱还没退回来？",
        "gold_primary": "退回商品需要先由仓库签收并审核，审核完成后退款才会原路退回。",
        "gold_paraphrase": "如果已经寄回商品但尚未收到退款，请先确认退货物流和售后审核是否已经完成。",
        "hard_negative": "申请退货时需要填写退货原因，并根据页面提供的地址寄回商品。",
        "topic_negative": "使用优惠券支付的订单取消后，优惠券是否退回取决于优惠券规则。",
        "easy_negative": "商品收藏列表可以在个人中心查看。"
    },
    {
        "query_id": "q005",
        "domain": "shopping",
        "topic": "invoice",
        "query": "买完东西以后在哪里开电子发票？",
        "gold_primary": "订单完成后，可在订单详情中的发票入口填写抬头并申请电子发票。",
        "gold_paraphrase": "需要电子发票时，请进入已完成订单，选择开票服务并提交发票信息。",
        "hard_negative": "企业发票抬头通常需要填写公司名称和纳税人识别号。",
        "topic_negative": "订单付款成功后，可以在订单详情页面查看支付记录。",
        "easy_negative": "收货地址可以设置为默认地址。"
    },
    {
        "query_id": "q006",
        "domain": "shopping",
        "topic": "change_address",
        "query": "订单已经下了，但是收货地址写错了怎么办？",
        "gold_primary": "订单尚未发货时，可以尝试联系商家或客服修改收货地址。",
        "gold_paraphrase": "如果下单后发现地址错误，应在发货前尽快通过订单客服申请更改配送地址。",
        "hard_negative": "用户可以在地址管理页面新增、删除或设置默认收货地址。",
        "topic_negative": "订单发货后可以在物流页面查看快递运输进度。",
        "easy_negative": "商品评价支持上传图片。"
    },
    {
        "query_id": "q007",
        "domain": "device",
        "topic": "phone_overheating",
        "query": "手机用一会儿就特别烫，有什么处理办法？",
        "gold_primary": "手机明显发热时可以关闭高耗电应用、暂停充电，并放置在通风环境中降温。",
        "gold_paraphrase": "设备温度过高时，建议停止大型游戏和后台任务，让手机静置散热后再继续使用。",
        "hard_negative": "高性能模式会提高处理器运行频率，因此可能增加手机的功耗和温度。",
        "topic_negative": "手机耗电过快时可以检查电池使用情况并限制高耗电后台应用。",
        "easy_negative": "屏幕亮度可以在显示设置中进行调整。"
    },
    {
        "query_id": "q008",
        "domain": "network",
        "topic": "wifi_slow",
        "query": "家里的无线网速度很慢，应该怎么排查？",
        "gold_primary": "无线网络速度较慢时，可以重启路由器、靠近接入点并检查是否有大量设备占用带宽。",
        "gold_paraphrase": "Wi-Fi变慢可以先测试宽带速度，再检查路由器位置、信号强度和联网设备数量。",
        "hard_negative": "双频路由器通常同时支持2.4GHz和5GHz无线网络。",
        "topic_negative": "如果无线网络完全无法连接，可以尝试忘记网络后重新输入密码。",
        "easy_negative": "电脑桌面背景可以更换为自定义图片。"
    },
    {
        "query_id": "q009",
        "domain": "office",
        "topic": "printer_offline",
        "query": "打印机一直显示离线，文件打不出来怎么办？",
        "gold_primary": "打印机显示离线时，应检查电源和连接状态，并确认系统中没有启用脱机使用打印机。",
        "gold_paraphrase": "无法打印且设备提示离线，可以重新连接打印机，并检查电脑中的打印队列和设备状态。",
        "hard_negative": "打印质量模糊时，可以检查墨盒余量并执行打印头清洁。",
        "topic_negative": "打印双面文档时需要在打印设置中启用双面打印选项。",
        "easy_negative": "电子表格中的单元格可以设置不同的边框格式。"
    },
    {
        "query_id": "q010",
        "domain": "computer",
        "topic": "file_recovery",
        "query": "刚刚误删了一个重要文件，还有办法恢复吗？",
        "gold_primary": "误删除文件后应先检查回收站，如果仍在其中可以直接执行还原操作。",
        "gold_paraphrase": "文件意外删除后，可以先从回收站恢复；如果已经永久删除，则需要尝试备份或恢复工具。",
        "hard_negative": "删除不需要的大文件可以释放磁盘空间。",
        "topic_negative": "重要文件建议定期备份到外部硬盘或云端存储。",
        "easy_negative": "鼠标指针速度可以在系统设置中调整。"
    },
    {
        "query_id": "q011",
        "domain": "office",
        "topic": "meeting_record",
        "query": "线上会议结束后，在哪里能找到会议录制？",
        "gold_primary": "会议录制完成处理后，可以在会议历史记录或云录制页面中查看。",
        "gold_paraphrase": "如果会议开启了录制，结束后可进入个人会议记录找到生成的视频文件。",
        "hard_negative": "主持人在会议进行过程中可以点击录制按钮开始保存会议内容。",
        "topic_negative": "参会人员可以在会议中打开或关闭自己的麦克风。",
        "easy_negative": "文档编辑器支持调整段落行距。"
    },
    {
        "query_id": "q012",
        "domain": "cloud",
        "topic": "storage_full",
        "query": "云盘提示空间不足，怎么才能继续上传文件？",
        "gold_primary": "云存储空间不足时，可以删除无用文件、清空回收站或升级存储容量。",
        "gold_paraphrase": "无法继续上传通常是因为容量已满，可以释放已有空间或者购买更大的存储套餐。",
        "hard_negative": "上传较大的文件时，所需时间取决于网络上行速度。",
        "topic_negative": "云盘文件可以通过生成分享链接发送给其他用户。",
        "easy_negative": "浏览器可以保存常用网站书签。"
    },
    {
        "query_id": "q013",
        "domain": "education",
        "topic": "drop_course",
        "query": "选错课程了，怎样把这门课退掉？",
        "gold_primary": "在学校规定的退选时间内，可以进入选课系统找到课程并提交退课操作。",
        "gold_paraphrase": "如果需要取消已经选择的课程，请在退选截止日期前通过教务系统办理退选。",
        "hard_negative": "选课系统开放期间，学生可以根据培养方案添加课程。",
        "topic_negative": "课程成绩公布后，可以在教务系统中查询最终成绩。",
        "easy_negative": "校园卡可以用于食堂消费。"
    },
    {
        "query_id": "q014",
        "domain": "education",
        "topic": "library_renew",
        "query": "借的书快到期了，我想多借一段时间怎么办？",
        "gold_primary": "图书尚未逾期且没有被其他读者预约时，可以登录图书馆账户办理续借。",
        "gold_paraphrase": "需要延长借阅期限时，可以在到期前通过图书馆系统提交续借申请。",
        "hard_negative": "图书超过归还日期后，可能会产生逾期记录或相关费用。",
        "topic_negative": "读者可以在图书馆网站查询某本书当前是否在馆。",
        "easy_negative": "校园邮箱密码可以在统一身份认证页面修改。"
    },
    {
        "query_id": "q015",
        "domain": "education",
        "topic": "dorm_network",
        "query": "宿舍突然上不了校园网了，该怎么检查？",
        "gold_primary": "宿舍校园网无法使用时，可以先检查网线或无线连接，再确认认证账号是否正常登录。",
        "gold_paraphrase": "校园网突然断开时，建议重新连接网络并检查认证页面、账号状态以及宿舍网络设备。",
        "hard_negative": "校园网登录通常需要使用学校统一身份认证账号。",
        "topic_negative": "校园无线网络在不同教学楼中的信号强度可能不同。",
        "easy_negative": "课程表可以导出为日历文件。"
    },
    {
        "query_id": "q016",
        "domain": "health_service",
        "topic": "cancel_appointment",
        "query": "预约了医院门诊但去不了了，怎么取消？",
        "gold_primary": "无法按时就诊时，可以在预约平台进入预约记录，并在允许取消的时间内办理退号。",
        "gold_paraphrase": "如果不能前往医院，请提前在挂号记录中取消预约，具体截止时间以医院规定为准。",
        "hard_negative": "门诊预约成功后，可以在预约记录中查看就诊时间和科室。",
        "topic_negative": "初次就诊时可能需要携带身份证件和医保相关材料。",
        "easy_negative": "天气预报可以查看未来几天的降雨概率。"
    },
    {
        "query_id": "q017",
        "domain": "finance",
        "topic": "lost_bank_card",
        "query": "银行卡找不到了，我现在应该先做什么？",
        "gold_primary": "发现银行卡丢失后，应尽快通过银行客服、手机银行或柜台办理挂失。",
        "gold_paraphrase": "银行卡遗失时应立即冻结或挂失卡片，避免他人继续使用账户资金。",
        "hard_negative": "银行卡密码连续输入错误达到一定次数后可能会被锁定。",
        "topic_negative": "更换银行卡后，部分绑定的自动扣款服务可能需要重新设置。",
        "easy_negative": "手机相册可以按照日期自动整理照片。"
    },
    {
        "query_id": "q018",
        "domain": "finance",
        "topic": "transfer_delay",
        "query": "钱已经转出去了，对方一直没收到是什么情况？",
        "gold_primary": "转账成功但对方尚未到账时，应检查转账状态、收款信息，并留意银行的到账处理时间。",
        "gold_paraphrase": "如果付款账户已经扣款而收款人未收到，可以查看交易是否仍在处理中，并联系银行查询。",
        "hard_negative": "进行银行转账前，应仔细核对收款人的姓名和账号信息。",
        "topic_negative": "跨行转账可能根据渠道和银行规定收取一定手续费。",
        "easy_negative": "手机闹钟可以设置重复提醒。"
    },
    {
        "query_id": "q019",
        "domain": "travel",
        "topic": "train_refund",
        "query": "行程取消了，已经买好的火车票怎么退？",
        "gold_primary": "尚未使用且符合退票条件的火车票，可以在购票平台的订单中申请退票。",
        "gold_paraphrase": "不再乘车时，可在规定时间内进入车票订单办理退票，手续费按相关规则计算。",
        "hard_negative": "火车票改签可以调整乘车日期、车次或席位，具体以可售车票为准。",
        "topic_negative": "乘车前可以在购票平台查看车站和检票口相关信息。",
        "easy_negative": "酒店房间通常在下午办理入住。"
    },
    {
        "query_id": "q020",
        "domain": "travel",
        "topic": "hotel_invoice",
        "query": "出差住完酒店以后，住宿发票在哪里申请？",
        "gold_primary": "酒店订单完成后，可以通过订单开票入口申请住宿发票，或直接联系酒店前台开具。",
        "gold_paraphrase": "退房后如需报销凭证，可在住宿订单中提交开票信息并申请电子发票。",
        "hard_negative": "企业报销时通常需要确保发票抬头和税号填写正确。",
        "topic_negative": "酒店入住时通常需要出示有效身份证件办理登记。",
        "easy_negative": "地图应用可以保存经常访问的地点。"
    }
]
ROLES=[('gold_primary',True),('gold_paraphrase',True),('hard_negative',False),('topic_negative',False),('easy_negative',False)]
queries=[]; corpus=[]; qrels={}
for idx,case in enumerate(CASES,1):
    qid=case['query_id']
    queries.append({'id':qid,'text':case['query'],'domain':case['domain'],'topic':case['topic']})
    rel=[]
    for ridx,(role,is_rel) in enumerate(ROLES,1):
        pid=f"p{idx:03d}_{ridx}"
        corpus.append({'id':pid,'text':case[role],'domain':case['domain'],'topic':case['topic'],'role':role,'source_query_id':qid})
        if is_rel: rel.append(pid)
    qrels[qid]={'relevant_ids':rel}

assert len(queries)==20 and len(corpus)==100
assert sum(len(v['relevant_ids']) for v in qrels.values())==40
assert len({x['id'] for x in queries})==20
assert len({x['id'] for x in corpus})==100
assert len({x['text'] for x in corpus})==100
print('Query数量：',len(queries))
print('Passage数量：',len(corpus))
print('Query-Passage相关关系数量：',sum(len(v['relevant_ids']) for v in qrels.values()))
print('Passage角色统计：', Counter(x['role'] for x in corpus))
print('Query Domain统计：', Counter(x['domain'] for x in queries))

(DATA_DIR/'semantic_corpus.json').write_text(json.dumps(corpus,ensure_ascii=False,indent=2),encoding='utf-8')
(DATA_DIR/'semantic_queries.json').write_text(json.dumps(queries,ensure_ascii=False,indent=2),encoding='utf-8')
(DATA_DIR/'semantic_qrels.json').write_text(json.dumps(qrels,ensure_ascii=False,indent=2),encoding='utf-8')
summary={'dataset_name':'seekdb_semantic_small','query_count':20,'passage_count':100,'relevant_passages_per_query':2,'total_relevant_pairs':40}
(DATA_DIR/'semantic_dataset_summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
print('实验3小型语义检索数据集准备完成')
