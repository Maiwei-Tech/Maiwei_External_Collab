// 共享盘现有市场词的中文阅读名；原词仍用于文件查询和产品映射。
const names: Record<string, string> = {
  "aa batteries": "5号电池",
  "aaa batteries": "7号电池",
  "air conditioning unit": "空调机",
  "air fryer liners": "空气炸锅垫纸",
  "air fryer": "空气炸锅",
  "anker power bank": "Anker 安克充电宝",
  "baby wipes": "婴儿湿巾",
  backpack: "背包",
  "beach bag": "沙滩包",
  "bedazzling kit": "贴钻装饰套装",
  "bedside table": "床头柜",
  biscuits: "饼干",
  bleach: "漂白剂",
  "blood pressure monitors": "血压计",
  "bottle bottle": "瓶子（原词重复，含义待确认）",
  bread: "面包",
  "bubble wrap": "气泡包装膜",
  c: "字母 C（含义待确认）",
  "car phone holder": "车载手机支架",
  "cat food": "猫粮",
  "cat litter": "猫砂",
  cheese: "奶酪",
  chicken: "鸡肉",
  chocolate: "巧克力",
  "christmas decorations": "圣诞装饰品",
  "clear pencil case": "透明笔袋",
  "clothes airer": "晾衣架",
  "clothes rail": "挂衣架",
  "coffee beans": "咖啡豆",
  "coffee machines": "咖啡机",
  coffee: "咖啡",
  collagen: "胶原蛋白",
  "colouring pencils": "彩色铅笔",
  "command strips": "Command 无痕粘贴条",
  "cooling towel": "冷感毛巾",
  "cowboy hat": "牛仔帽",
  "cr2032 batteries": "CR2032 纽扣电池",
  "creatine monohydrate powder": "一水肌酸粉",
  creatine: "肌酸",
  crisps: "薯片",
  "cutlery set": "刀叉餐具套装",
  desk: "书桌",
  dildo: "仿真阳具",
  "dishwasher tablets": "洗碗机清洁块",
  "dog cooling mat": "狗狗降温垫",
  "dog food": "狗粮",
  "dog treats": "狗狗零食",
  "door stop": "门挡",
  "dry shampoo": "免水洗洗发喷雾",
  "ear buds": "入耳式耳机",
  "ear plugs": "隔音耳塞",
  eggs: "鸡蛋",
  "electric toothbrush": "电动牙刷",
  electrolytes: "电解质",
  "extension lead": "电源延长插排",
  "fabric conditioner": "衣物柔顺剂",
  "fairy lights": "装饰灯串",
  fan: "风扇",
  "first aid kit": "急救包",
  "fly zapper": "灭蝇器",
  friends: "朋友（可能为作品名，待确认）",
  "fruit fly trap": "果蝇诱捕器",
  "gaming chair": "电竞椅",
  "gaming pc": "游戏电脑",
  "gifts for women": "女士礼物",
  "glue stick": "固体胶棒",
  "hair clips": "发夹",
  "hair dryer": "吹风机",
  headphones: "耳机",
  highlighters: "荧光笔",
  horror: "恐怖题材",
  "ice cube tray": "制冰格",
  iron: "熨斗",
  it: "含义待确认（代词或作品名）",
  kettle: "烧水壶",
  "kitchen bin": "厨房垃圾桶",
  "kitchen roll": "厨房纸巾",
  lanterns: "灯笼／提灯",
  laptop: "笔记本电脑",
  "laundry basket": "洗衣篮",
  "led strip light": "LED 灯带",
  "legally blonde": "律政俏佳人",
  "lunch bag": "午餐包",
  "lunch box": "午餐盒",
  "lymphatic drainage drops": "淋巴引流滴剂（原词译名）",
  "magnesium glycinate": "甘氨酸镁",
  magnesium: "镁",
  mascara: "睫毛膏",
  "mattress topper": "床垫加垫",
  michael: "迈克尔（具体所指待确认）",
  "microwave egg poacher": "微波炉煮蛋器",
  microwave: "微波炉",
  milk: "牛奶",
  "mini fridge": "迷你冰箱",
  mop: "拖把",
  "mosquito repellent bracelet": "驱蚊手环",
  mouthwash: "漱口水",
  "nail clippers": "指甲剪",
  "nail glue": "美甲胶水",
  "name labels for clothes kids": "儿童衣物姓名标签",
  notebook: "笔记本",
  obsession: "痴迷（可能为作品或产品名，待确认）",
  "office chair": "办公椅",
  "parcel bags": "快递包装袋",
  "pencil case for girls": "女孩笔袋",
  "pencil case": "笔袋",
  pencils: "铅笔",
  pens: "笔",
  "picnic blanket": "野餐垫",
  pillows: "枕头",
  "poncho waterproof adult": "成人防水雨披",
  poncho: "斗篷／披风",
  "pool inflatables": "泳池充气用品",
  "portable charger": "便携充电宝",
  "power bank fast charging": "快充充电宝",
  "power bank": "充电宝",
  "pregnancy test": "验孕试纸／验孕棒",
  projector: "投影仪",
  "protein powder": "蛋白粉",
  "puppy pads": "幼犬尿垫",
  r: "字母 R（含义待确认）",
  "rain poncho": "雨披",
  "rakhi for brothers": "送兄弟的 Rakhi 节手绳",
  re: "含义待确认（缩写或作品名）",
  "resistance bands": "健身弹力带",
  "rice cooker": "电饭煲",
  ruler: "尺子",
  "school bags for girls": "女孩书包",
  "scientific calculator": "科学计算器",
  shampoo: "洗发水",
  "shoe rack": "鞋架",
  "shower curtain": "浴帘",
  "shower gel": "沐浴露",
  "shower head": "淋浴花洒",
  "squishy toys": "软胶解压玩具",
  squishy: "软胶解压玩具",
  sweets: "糖果",
  tablet: "平板电脑",
  "teacher gifts for women": "女教师礼物",
  ted: "泰德（具体所指待确认）",
  "thank you cards": "感谢卡",
  the: "英语定冠词（市场含义待确认）",
  "toilet brush": "马桶刷",
  "toilet roll": "卫生卷纸",
  "toilet seat": "马桶座圈",
  "tongue scraper": "刮舌器",
  toothbrush: "牙刷",
  toothpaste: "牙膏",
  toy: "玩具",
  tv: "电视",
  umbrella: "雨伞",
  "usb c charger cable": "USB-C 充电线",
  "vacuum storage bags": "真空收纳袋",
  "vitamin d": "维生素 D",
  "walking pad": "走步机",
  wardrobe: "衣柜",
  "washing machine cleaner": "洗衣机清洁剂",
  "washing up liquid": "洗洁精",
  "water bottle": "水杯／水壶",
  "water flosser": "冲牙器",
  water: "水",
  "white vinegar": "白醋",
  "whiteboard pens": "白板笔",
  wicked: "邪恶的（可能为作品名，待确认）"
};

export function bilingualMarketKeyword(keyword: string): string {
  const key = keyword
    .trim()
    .toLowerCase()
    .replace(/[_\s]+/g, " ");
  const chinese = names[key];
  return chinese ? `${chinese} / ${keyword}` : `${keyword}（中文待补充）`;
}


export interface MarketCandidate { site: string; keyword: string; score: number; reason: string }
const normalize = (value: string) => value.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();
const phraseIn = (text: string, phrase: string) => (` ${normalize(text)} `).includes(` ${normalize(phrase)} `);
/** Read-only preview suggestions, never a persisted product/category attribution. */
export function suggestProductMarkets(
  markets: { site: string; keyword: string; error?: string }[], site: string,
  titles: string[], trafficWords: string[] = []
): MarketCandidate[] {
  if (!site) return [];
  return markets.filter(m => m.site === site && !m.error).flatMap(m => {
    const key = normalize(m.keyword);
    if (key.length < 3 || ["the", "toy", "water", "it", "for", "with"].includes(key)) return [];
    const exactTraffic = trafficWords.some(word => normalize(word) === key);
    const titleMatch = titles.some(title => phraseIn(title, m.keyword));
    const chinese = (names[key] || "").split(/[／/]/).filter(word => word.length >= 2 && !/[（(]/.test(word));
    const chineseMatch = chinese.find(word => titles.some(title => title.includes(word)));
    if (exactTraffic || titleMatch || chineseMatch) return [{ ...m, score: exactTraffic ? 100 : 90,
      reason: exactTraffic ? "产品反查流量词与市场词一致" : titleMatch ? "产品标题包含完整市场词" : `产品名称包含「${chineseMatch}」` }];
    const tokens = key.split(" ").filter(w => w.length > 2 && !["for", "with", "and", "the", "set"].includes(w));
    const overlaps = Math.max(0, ...titles.map(title => tokens.filter(word => phraseIn(title, word)).length));
    if (tokens.length >= 2 && overlaps >= 2 && overlaps / tokens.length >= 0.66)
      return [{ ...m, score: 60, reason: `产品标题命中 ${overlaps}/${tokens.length} 个市场词要素，需核对用途` }];
    return [];
  }).sort((a,b) => b.score-a.score || a.keyword.localeCompare(b.keyword));
}

export function automaticMarketCandidate(candidates: MarketCandidate[]): MarketCandidate | undefined {
  const strong = candidates.filter(c => c.score >= 90);
  return strong.length === 1 ? strong[0] : undefined;
}
