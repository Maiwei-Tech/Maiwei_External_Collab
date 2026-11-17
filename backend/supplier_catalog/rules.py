"""可解释的供应品类规则；名称只是商品证据，不凭公司名称推定经营资质。"""
import re
from collections import Counter

VERSION = '2026-10-29.v3'

DIRECT = {
 '装扮类产品':'节庆派对与装扮','时尚类目':'服饰鞋帽与配件','宠物用品':'宠物用品',
 '家居用品':'家居收纳与日用','厨房生活类产品':'厨房餐饮与烘焙','运动户外产品':'运动户外',
 '旅行类产品':'箱包旅行','圣诞节':'节庆派对与装扮','万圣节':'节庆派对与装扮',
 '文具及办公产品':'文具办公与手工','办公用品':'文具办公与手工','花园类产品':'园艺与装饰',
 'Baby类产品':'母婴用品','DIY与工具':'五金工具与DIY','个护类产品':'美妆个护',
 '汽配类目':'汽车摩配','电子产品配件':'电子电器与照明','包材':'包装耗材',
 '厨房用品类':'厨房餐饮与烘焙','家居装饰产品':'园艺与装饰','美妆及个护类产品':'美妆个护',
 '美妆及个护':'美妆个护','运动类产品':'运动户外','婚礼季':'节庆派对与装扮',
 '情人节':'节庆派对与装扮','帕特里克节':'节庆派对与装扮','母亲节':'节庆派对与装扮',
 '父亲节':'节庆派对与装扮','教师节':'节庆派对与装扮',
 '玩具和游戏':'玩具益智','时尚':'服饰鞋帽与配件','家居和厨房':'家居收纳与日用',
}
KEYWORDS = {
 '节庆派对与装扮':'万圣|圣诞|复活节|情人节|派对|生日|婚礼|新娘|装扮|cosplay|halloween|christmas|party|easter|面具|假发|气球|拉花|彩旗|头纱|魔杖|海盗|假胡子|学士服|充气吉他',
 '服饰鞋帽与配件':'围巾|袜|手套|裙|披肩|裤|上衣|T恤|帽|鞋|腰带|领带|袖套|眼镜|太阳镜|围裙|发箍|发带|头巾|发夹|发绳|头绳|scarf|socks|dress|shirt',
 '家居收纳与日用':'收纳|衣架|挂钩|壁钩|粘钩|垃圾|清洁|床单|枕套|被套|毛巾|地毯|窗帘|浴室|门垫|防滑垫|折扇|丝扇|扇子|storage|hanger',
 '厨房餐饮与烘焙':'厨房|烘焙|蛋糕|餐具|餐盘|餐垫|餐巾|杯|勺|叉|锅|饭盒|饼干模|刀叉|吸管|kitchen|baking|cutlery',
 '玩具益智':'玩具|积木|拼图|解压|泡泡机|弹射|娃娃|毛绒|益智|悠悠球|飞盘|玩偶|toy|puzzle|fidget',
 '美妆个护':'化妆|美甲|睫毛|粉扑|梳子|护肤|修眉|美发|洗脸|指甲|按摩|makeup|nail|cosmetic',
 '珠宝饰品':'项链|耳环|耳钉|戒指|手链|脚链|胸针|珠宝|necklace|earring|jewelry',
 '文具办公与手工':'文具|铅笔|圆珠笔|笔袋|记事本|贴纸|书签|剪纸|彩纸|缝纫|刺绣|画笔|蜡笔|颜料|印章|信封|贺卡|stationery|sticker',
 '五金工具与DIY':'螺丝|扳手|五金|钳|钻头|螺母|测量|焊接|砂纸|工具箱|screw|wrench|pliers',
 '电子电器与照明':'灯串|灯带|LED|照明|台灯|电池|充电|USB|耳机|数据线|手机壳|支架手机|灯泡|led|charger|earphone',
 '运动户外':'露营|钓鱼|健身|瑜伽|游泳|运动|骑行|帐篷|登山|篮球|足球|滑雪|camping|fishing|fitness',
 '宠物用品':'宠物|猫咪|猫砂|猫抓|狗狗|狗绳|牵引绳|狗项圈|喂食|宠物碗|pet|dog|cat toy',
 '园艺与装饰':'花盆|园艺|仿真花|花环|绿植|盆栽|浇水|花园|种植|花瓶|墙饰|雕像|摆件|garden|planter',
 '包装耗材':'包装袋|包装盒|纸袋|快递袋|气泡膜|封箱|礼品袋|礼品盒|礼盒|packaging',
 '箱包旅行':'背包|旅行|行李|钱包|挎包|手提包|腰包|帆布包|护照|行李牌|收纳旅行|luggage|travel|backpack',
 '汽车摩配':'车载|汽车|摩托|后视镜|方向盘|车贴|轮胎|car accessory',
 '母婴用品':'婴儿|母婴|奶瓶|安抚奶嘴|口水巾|宝宝|baby|infant',
}
def _pattern(value):
    terms = []
    for term in value.split('|'):
        if term.isascii():
            terms.append(r'(?<![a-z])'+re.escape(term)+r'(?![a-z])')
        else:
            terms.append(re.escape(term))
    return re.compile('|'.join(terms),re.I)


PATTERNS = {key: _pattern(value) for key, value in KEYWORDS.items()}
BROAD = {'时尚类目':{'服饰鞋帽与配件','珠宝饰品'},'时尚':{'服饰鞋帽与配件','珠宝饰品'},
         '家居及厨房用品':{'家居收纳与日用','厨房餐饮与烘焙'},
         '派对玩具类产品':{'节庆派对与装扮','玩具益智'}}


def classify_product(name, erp_category='', mapping=None):
    original = str(erp_category or '').strip()
    mapped = (mapping or {}).get(original, original)
    if mapped in DIRECT and mapped not in BROAD:
        return {'category': DIRECT[mapped], 'confidence': '高', 'method': '产品档案类目', 'evidence': original, 'candidates': []}
    text = str(name or '')
    if re.fullmatch(r'\s*(运费|补差价|差价|补款|测试商品)\s*', text):
        return {'category': '非实物与费用', 'confidence': '中', 'method': '商品名称规则', 'evidence': text, 'candidates': []}
    scores = Counter()
    evidence = {}
    for category, pattern in PATTERNS.items():
        hits = sorted(set(m.group(0).lower() for m in pattern.finditer(text)))
        if hits:
            scores[category] = sum(3 if len(h) >= 3 else 2 for h in hits)
            evidence[category] = hits
    if scores:
        if mapped in BROAD:
            narrowed = Counter({k:v for k,v in scores.items() if k in BROAD[mapped]})
            if narrowed:
                scores = narrowed
            else:
                return {'category':'待核对','confidence':'低','method':'档案大类与名称线索不一致',
                        'evidence':original+' / '+text,'candidates':sorted(set(scores)|BROAD[mapped])}
        ranked = scores.most_common()
        if len(ranked) == 1 or ranked[0][1] > ranked[1][1]:
            cat = ranked[0][0]
            return {'category': cat, 'confidence': '中', 'method': '档案大类＋商品名细分' if mapped in BROAD else '商品名称规则',
                    'evidence': (original+' / ' if mapped in BROAD else '')+'、'.join(evidence[cat]), 'candidates': [c for c, _ in ranked[1:3]]}
        return {'category': '待核对', 'confidence': '低', 'method': '名称多类冲突', 'evidence': text,
                'candidates': [c for c, s in ranked if s == ranked[0][1]]}
    if original == '派对玩具类产品':
        return {'category': '节庆派对与装扮', 'confidence': '中', 'method': '宽泛档案类目', 'evidence': original, 'candidates': ['玩具益智']}
    if mapped in DIRECT:
        return {'category': DIRECT[mapped], 'confidence': '中', 'method': '宽泛档案类目', 'evidence': original, 'candidates': []}
    return {'category': '待核对', 'confidence': '低', 'method': '证据不足', 'evidence': original or text, 'candidates': []}
