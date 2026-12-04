import guilinWebp from '@/assets/images/destinations/guilin-lijiang-card-800.webp'
import nanningWebp from '@/assets/images/destinations/nanning-skyline-card-800.webp'
import liuzhouWebp from '@/assets/images/destinations/liuzhou-liujiang-card-800.webp'
import { getCityLogo, type CityLogo } from './cityLogos'

export type DistrictType = 'urban' | 'county' | 'countyLevelCity'

export type District = {
  slug: string
  zh: string
  en: string
  districtType: DistrictType
}

export type DistrictGroup = {
  slug: 'urban'
  zh: '市区'
  en: 'Urban core'
  districtType: 'urban'
  isGroup: true
  children: District[]
}

export type DistrictNode = District | DistrictGroup

export type Destination = {
  key: string
  icon: string
  cityLogo?: CityLogo
  heroPhoto?: {
    jpg: string
    webp: string
  }
  districtsComplete: boolean
  districts: District[]
}

type DistrictSeed = Omit<District, 'districtType'>
type DestinationSeed = Omit<Destination, 'cityLogo' | 'districts'> & {
  districts: DistrictSeed[]
}

const destinationSeed: DestinationSeed[] = [
  {
    key: 'guilin',
    icon: 'guilin',
    heroPhoto: { jpg: guilinWebp, webp: guilinWebp },
    districtsComplete: true,
    districts: [
      { slug: 'xiufeng', zh: '秀峰区', en: 'Xiufeng District' },
      { slug: 'diecai', zh: '叠彩区', en: 'Diecai District' },
      { slug: 'xiangshan', zh: '象山区', en: 'Xiangshan District' },
      { slug: 'qixing', zh: '七星区', en: 'Qixing District' },
      { slug: 'yanshan', zh: '雁山区', en: 'Yanshan District' },
      { slug: 'lingui', zh: '临桂区', en: 'Lingui District' },
      { slug: 'yangshuo', zh: '阳朔县', en: 'Yangshuo County' },
      { slug: 'lingchuan', zh: '灵川县', en: 'Lingchuan County' },
      { slug: 'quanzhou', zh: '全州县', en: 'Quanzhou County' },
      { slug: 'xingan', zh: '兴安县', en: "Xing'an County" },
      { slug: 'yongfu', zh: '永福县', en: 'Yongfu County' },
      { slug: 'guanyang', zh: '灌阳县', en: 'Guanyang County' },
      { slug: 'longsheng', zh: '龙胜各族自治县', en: 'Longsheng Various Nationalities Autonomous County' },
      { slug: 'ziyuan', zh: '资源县', en: 'Ziyuan County' },
      { slug: 'pingle', zh: '平乐县', en: 'Pingle County' },
      { slug: 'gongcheng', zh: '恭城瑶族自治县', en: 'Gongcheng Yao Autonomous County' },
      { slug: 'lipu', zh: '荔浦市', en: 'Lipu City' }
    ]
  },
  {
    key: 'nanning',
    icon: 'nanning',
    heroPhoto: { jpg: nanningWebp, webp: nanningWebp },
    districtsComplete: true,
    districts: [
      { slug: 'xingning', zh: '兴宁区', en: 'Xingning District' },
      { slug: 'qingxiu', zh: '青秀区', en: 'Qingxiu District' },
      { slug: 'jiangnan', zh: '江南区', en: 'Jiangnan District' },
      { slug: 'xixiangtang', zh: '西乡塘区', en: 'Xixiangtang District' },
      { slug: 'liangqing', zh: '良庆区', en: 'Liangqing District' },
      { slug: 'yongning', zh: '邕宁区', en: 'Yongning District' },
      { slug: 'wuming', zh: '武鸣区', en: 'Wuming District' },
      { slug: 'longan', zh: '隆安县', en: "Long'an County" },
      { slug: 'mashan', zh: '马山县', en: 'Mashan County' },
      { slug: 'shanglin', zh: '上林县', en: 'Shanglin County' },
      { slug: 'binyang', zh: '宾阳县', en: 'Binyang County' },
      { slug: 'hengzhou', zh: '横州市', en: 'Hengzhou City' }
    ]
  },
  {
    key: 'liuzhou',
    icon: 'liuzhou',
    heroPhoto: { jpg: liuzhouWebp, webp: liuzhouWebp },
    districtsComplete: true,
    districts: [
      { slug: 'chengzhong', zh: '城中区', en: 'Chengzhong District' },
      { slug: 'yufeng', zh: '鱼峰区', en: 'Yufeng District' },
      { slug: 'liunan', zh: '柳南区', en: 'Liunan District' },
      { slug: 'liubei', zh: '柳北区', en: 'Liubei District' },
      { slug: 'liujiang', zh: '柳江区', en: 'Liujiang District' },
      { slug: 'liucheng', zh: '柳城县', en: 'Liucheng County' },
      { slug: 'luzhai', zh: '鹿寨县', en: 'Luzhai County' },
      { slug: 'rongan', zh: '融安县', en: "Rong'an County" },
      { slug: 'rongshui', zh: '融水苗族自治县', en: 'Rongshui Miao Autonomous County' },
      { slug: 'sanjiang', zh: '三江侗族自治县', en: 'Sanjiang Dong Autonomous County' }
    ]
  },
  {
    key: 'wuzhou',
    icon: 'pin',
    districtsComplete: true,
    districts: [
      { slug: 'wanxiu', zh: '万秀区', en: 'Wanxiu District' },
      { slug: 'changzhou', zh: '长洲区', en: 'Changzhou District' },
      { slug: 'longwei', zh: '龙圩区', en: 'Longxu District' },
      { slug: 'cangwu', zh: '苍梧县', en: 'Cangwu County' },
      { slug: 'tengxian', zh: '藤县', en: 'Tengxian County' },
      { slug: 'mengshan', zh: '蒙山县', en: 'Mengshan County' },
      { slug: 'cenxi', zh: '岑溪市', en: 'Cenxi City' }
    ]
  },
  {
    key: 'beihai',
    icon: 'pin',
    districtsComplete: true,
    districts: [
      { slug: 'haicheng', zh: '海城区', en: 'Haicheng District' },
      { slug: 'yinhai', zh: '银海区', en: 'Yinhai District' },
      { slug: 'tieshangang', zh: '铁山港区', en: 'Tieshangang District' },
      { slug: 'hepu', zh: '合浦县', en: 'Hepu County' }
    ]
  },
  {
    key: 'fangchenggang',
    icon: 'pin',
    districtsComplete: true,
    districts: [
      { slug: 'gangkou', zh: '港口区', en: 'Gangkou District' },
      { slug: 'fangcheng', zh: '防城区', en: 'Fangcheng District' },
      { slug: 'shangsi', zh: '上思县', en: 'Shangsi County' },
      { slug: 'dongxing', zh: '东兴市', en: 'Dongxing City' }
    ]
  },
  {
    key: 'qinzhou',
    icon: 'pin',
    districtsComplete: true,
    districts: [
      { slug: 'qinnan', zh: '钦南区', en: 'Qinnan District' },
      { slug: 'qinbei', zh: '钦北区', en: 'Qinbei District' },
      { slug: 'lingshan', zh: '灵山县', en: 'Lingshan County' },
      { slug: 'pubei', zh: '浦北县', en: 'Pubei County' }
    ]
  },
  {
    key: 'guigang',
    icon: 'pin',
    districtsComplete: true,
    districts: [
      { slug: 'gangbei', zh: '港北区', en: 'Gangbei District' },
      { slug: 'gangnan', zh: '港南区', en: 'Gangnan District' },
      { slug: 'tantang', zh: '覃塘区', en: 'Tantang District' },
      { slug: 'pingnan', zh: '平南县', en: 'Pingnan County' },
      { slug: 'guiping', zh: '桂平市', en: 'Guiping City' }
    ]
  },
  {
    key: 'yulin',
    icon: 'pin',
    districtsComplete: true,
    districts: [
      { slug: 'yuzhou', zh: '玉州区', en: 'Yuzhou District' },
      { slug: 'fumian', zh: '福绵区', en: 'Fumian District' },
      { slug: 'rongxian', zh: '容县', en: 'Rongxian County' },
      { slug: 'luchuan', zh: '陆川县', en: 'Luchuan County' },
      { slug: 'bobai', zh: '博白县', en: 'Bobai County' },
      { slug: 'xingye', zh: '兴业县', en: 'Xingye County' },
      { slug: 'beiliu', zh: '北流市', en: 'Beiliu City' }
    ]
  },
  {
    key: 'baise',
    icon: 'pin',
    districtsComplete: true,
    districts: [
      { slug: 'youjiang', zh: '右江区', en: 'Youjiang District' },
      { slug: 'tianyang', zh: '田阳区', en: 'Tianyang District' },
      { slug: 'tiandong', zh: '田东县', en: 'Tiandong County' },
      { slug: 'pingguo', zh: '平果市', en: 'Pingguo City' },
      { slug: 'debao', zh: '德保县', en: 'Debao County' },
      { slug: 'jingxi', zh: '靖西市', en: 'Jingxi City' },
      { slug: 'napo', zh: '那坡县', en: 'Napo County' },
      { slug: 'lingyun', zh: '凌云县', en: 'Lingyun County' },
      { slug: 'leye', zh: '乐业县', en: 'Leye County' },
      { slug: 'tianlin', zh: '田林县', en: 'Tianlin County' },
      { slug: 'longlin', zh: '隆林各族自治县', en: 'Longlin Various Nationalities Autonomous County' },
      { slug: 'xilin', zh: '西林县', en: 'Xilin County' }
    ]
  },
  {
    key: 'hezhou',
    icon: 'pin',
    districtsComplete: true,
    districts: [
      { slug: 'babu', zh: '八步区', en: 'Babu District' },
      { slug: 'pinggui', zh: '平桂区', en: 'Pinggui District' },
      { slug: 'zhaoping', zh: '昭平县', en: 'Zhaoping County' },
      { slug: 'zhongshan', zh: '钟山县', en: 'Zhongshan County' },
      { slug: 'fuchuan', zh: '富川瑶族自治县', en: 'Fuchuan Yao Autonomous County' }
    ]
  },
  {
    key: 'hechi',
    icon: 'pin',
    districtsComplete: true,
    districts: [
      { slug: 'jinchengjiang', zh: '金城江区', en: 'Jinchengjiang District' },
      { slug: 'yizhou', zh: '宜州区', en: 'Yizhou District' },
      { slug: 'nandan', zh: '南丹县', en: 'Nandan County' },
      { slug: 'tiane', zh: '天峨县', en: "Tian'e County" },
      { slug: 'fengshan', zh: '凤山县', en: 'Fengshan County' },
      { slug: 'donglan', zh: '东兰县', en: 'Donglan County' },
      { slug: 'bama', zh: '巴马瑶族自治县', en: 'Bama Yao Autonomous County' },
      { slug: 'duan', zh: '都安瑶族自治县', en: "Du'an Yao Autonomous County" },
      { slug: 'dahua', zh: '大化瑶族自治县', en: 'Dahua Yao Autonomous County' },
      { slug: 'luocheng', zh: '罗城仫佬族自治县', en: 'Luocheng Mulao Autonomous County' },
      { slug: 'huanjiang', zh: '环江毛南族自治县', en: 'Huanjiang Maonan Autonomous County' }
    ]
  },
  {
    key: 'laibin',
    icon: 'pin',
    districtsComplete: true,
    districts: [
      { slug: 'xingbin', zh: '兴宾区', en: 'Xingbin District' },
      { slug: 'xincheng', zh: '忻城县', en: 'Xincheng County' },
      { slug: 'xiangzhou', zh: '象州县', en: 'Xiangzhou County' },
      { slug: 'wuxuan', zh: '武宣县', en: 'Wuxuan County' },
      { slug: 'jinxiu', zh: '金秀瑶族自治县', en: 'Jinxiu Yao Autonomous County' },
      { slug: 'heshan', zh: '合山市', en: 'Heshan City' }
    ]
  },
  {
    key: 'chongzuo',
    icon: 'pin',
    districtsComplete: true,
    districts: [
      { slug: 'jiangzhou', zh: '江州区', en: 'Jiangzhou District' },
      { slug: 'fusui', zh: '扶绥县', en: 'Fusui County' },
      { slug: 'ningming', zh: '宁明县', en: 'Ningming County' },
      { slug: 'longzhou', zh: '龙州县', en: 'Longzhou County' },
      { slug: 'daxin', zh: '大新县', en: 'Daxin County' },
      { slug: 'tiandeng', zh: '天等县', en: 'Tiandeng County' },
      { slug: 'pingxiang', zh: '凭祥市', en: 'Pingxiang City' }
    ]
  }
]

// 台账没有 adcode/行政层级字段，因此按「城市 + 区县中文名」对照显式行政区划名册。
// 未入册的功能区或空名称不进入市区汇总，不再根据名称后缀猜测层级。
const districtTypeByCity: Record<string, Record<string, DistrictType>> = {
  guilin: {
    秀峰区: 'urban', 叠彩区: 'urban', 象山区: 'urban', 七星区: 'urban', 雁山区: 'urban', 临桂区: 'urban',
    阳朔县: 'county', 灵川县: 'county', 全州县: 'county', 兴安县: 'county', 永福县: 'county', 灌阳县: 'county',
    龙胜各族自治县: 'county', 资源县: 'county', 平乐县: 'county', 恭城瑶族自治县: 'county', 荔浦市: 'countyLevelCity'
  },
  nanning: {
    兴宁区: 'urban', 青秀区: 'urban', 江南区: 'urban', 西乡塘区: 'urban', 良庆区: 'urban', 邕宁区: 'urban', 武鸣区: 'urban',
    隆安县: 'county', 马山县: 'county', 上林县: 'county', 宾阳县: 'county', 横州市: 'countyLevelCity'
  },
  liuzhou: {
    城中区: 'urban', 鱼峰区: 'urban', 柳南区: 'urban', 柳北区: 'urban', 柳江区: 'urban',
    柳城县: 'county', 鹿寨县: 'county', 融安县: 'county', 融水苗族自治县: 'county', 三江侗族自治县: 'county'
  },
  wuzhou: {
    万秀区: 'urban', 长洲区: 'urban', 龙圩区: 'urban', 苍梧县: 'county', 藤县: 'county', 蒙山县: 'county', 岑溪市: 'countyLevelCity'
  },
  beihai: {
    海城区: 'urban', 银海区: 'urban', 铁山港区: 'urban', 合浦县: 'county'
  },
  fangchenggang: {
    港口区: 'urban', 防城区: 'urban', 上思县: 'county', 东兴市: 'countyLevelCity'
  },
  qinzhou: {
    钦南区: 'urban', 钦北区: 'urban', 灵山县: 'county', 浦北县: 'county'
  },
  guigang: {
    港北区: 'urban', 港南区: 'urban', 覃塘区: 'urban', 平南县: 'county', 桂平市: 'countyLevelCity'
  },
  yulin: {
    玉州区: 'urban', 福绵区: 'urban', 容县: 'county', 陆川县: 'county', 博白县: 'county', 兴业县: 'county', 北流市: 'countyLevelCity'
  },
  baise: {
    右江区: 'urban', 田阳区: 'urban', 田东县: 'county', 德保县: 'county', 平果市: 'countyLevelCity', 靖西市: 'countyLevelCity',
    那坡县: 'county', 凌云县: 'county', 乐业县: 'county', 田林县: 'county', 隆林各族自治县: 'county', 西林县: 'county'
  },
  hezhou: {
    八步区: 'urban', 平桂区: 'urban', 昭平县: 'county', 钟山县: 'county', 富川瑶族自治县: 'county'
  },
  hechi: {
    金城江区: 'urban', 宜州区: 'urban', 南丹县: 'county', 天峨县: 'county', 凤山县: 'county', 东兰县: 'county',
    巴马瑶族自治县: 'county', 都安瑶族自治县: 'county', 大化瑶族自治县: 'county', 罗城仫佬族自治县: 'county', 环江毛南族自治县: 'county'
  },
  laibin: {
    兴宾区: 'urban', 忻城县: 'county', 象州县: 'county', 武宣县: 'county', 金秀瑶族自治县: 'county', 合山市: 'countyLevelCity'
  },
  chongzuo: {
    江州区: 'urban', 扶绥县: 'county', 宁明县: 'county', 龙州县: 'county', 大新县: 'county', 天等县: 'county', 凭祥市: 'countyLevelCity'
  }
}

export function getDistrictType(cityKey: string | undefined, districtName: string): DistrictType | undefined {
  if (!cityKey || !districtName) return undefined
  return districtTypeByCity[cityKey]?.[districtName]
}

export function getUrbanDistrictNames(cityKey: string | undefined): string[] {
  if (!cityKey) return []
  return Object.entries(districtTypeByCity[cityKey] ?? {})
    .filter(([, type]) => type === 'urban')
    .map(([name]) => name)
}

export const destinations: Destination[] = destinationSeed.map(destination => ({
  ...destination,
  cityLogo: getCityLogo(destination.key),
  districts: destination.districts.map(district => ({
    ...district,
    districtType: getDistrictType(destination.key, district.zh) ?? 'county'
  }))
}))

export function isDistrictGroup(node: DistrictNode): node is DistrictGroup {
  return 'isGroup' in node && node.isGroup
}

export function groupDistricts(districts: District[]): DistrictNode[] {
  const urban = districts.filter(district => district.districtType === 'urban')
  const nodes: DistrictNode[] = urban.length
    ? [{ slug: 'urban', zh: '市区', en: 'Urban core', districtType: 'urban', isGroup: true, children: urban }]
    : []
  nodes.push(...districts.filter(district => district.districtType !== 'urban'))
  return nodes
}

export function findDestination(key: string | undefined) {
  return destinations.find(destination => destination.key === key)
}
