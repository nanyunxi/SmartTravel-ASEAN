import shanshuiSvg from '@/assets/images/scenic-categories/b/24/scenic-cat-shanshui.svg'
import shanshuiSvgRaw from '@/assets/images/scenic-categories/b/24/scenic-cat-shanshui.svg?raw'
import shanshuiPng32 from '@/assets/images/scenic-categories/b/32/scenic-cat-shanshui.png'
import shanshuiPng48 from '@/assets/images/scenic-categories/b/48/scenic-cat-shanshui.png'
import renwenSvg from '@/assets/images/scenic-categories/b/24/scenic-cat-renwen.svg'
import renwenSvgRaw from '@/assets/images/scenic-categories/b/24/scenic-cat-renwen.svg?raw'
import renwenPng32 from '@/assets/images/scenic-categories/b/32/scenic-cat-renwen.png'
import renwenPng48 from '@/assets/images/scenic-categories/b/48/scenic-cat-renwen.png'
import leyuanSvg from '@/assets/images/scenic-categories/b/24/scenic-cat-leyuan.svg'
import leyuanSvgRaw from '@/assets/images/scenic-categories/b/24/scenic-cat-leyuan.svg?raw'
import leyuanPng32 from '@/assets/images/scenic-categories/b/32/scenic-cat-leyuan.png'
import leyuanPng48 from '@/assets/images/scenic-categories/b/48/scenic-cat-leyuan.png'
import hongseSvg from '@/assets/images/scenic-categories/b/24/scenic-cat-hongse.svg'
import hongseSvgRaw from '@/assets/images/scenic-categories/b/24/scenic-cat-hongse.svg?raw'
import hongsePng32 from '@/assets/images/scenic-categories/b/32/scenic-cat-hongse.png'
import hongsePng48 from '@/assets/images/scenic-categories/b/48/scenic-cat-hongse.png'
import gongyeSvg from '@/assets/images/scenic-categories/b/24/scenic-cat-gongye.svg'
import gongyeSvgRaw from '@/assets/images/scenic-categories/b/24/scenic-cat-gongye.svg?raw'
import gongyePng32 from '@/assets/images/scenic-categories/b/32/scenic-cat-gongye.png'
import gongyePng48 from '@/assets/images/scenic-categories/b/48/scenic-cat-gongye.png'
import xiangcunSvg from '@/assets/images/scenic-categories/b/24/scenic-cat-xiangcun.svg'
import xiangcunSvgRaw from '@/assets/images/scenic-categories/b/24/scenic-cat-xiangcun.svg?raw'
import xiangcunPng32 from '@/assets/images/scenic-categories/b/32/scenic-cat-xiangcun.png'
import xiangcunPng48 from '@/assets/images/scenic-categories/b/48/scenic-cat-xiangcun.png'
import qitaSvg from '@/assets/images/scenic-categories/b/24/scenic-cat-qita.svg'
import qitaSvgRaw from '@/assets/images/scenic-categories/b/24/scenic-cat-qita.svg?raw'
import qitaPng32 from '@/assets/images/scenic-categories/b/32/scenic-cat-qita.png'
import qitaPng48 from '@/assets/images/scenic-categories/b/48/scenic-cat-qita.png'

export const scenicCategorySlugs = ['shanshui', 'renwen', 'leyuan', 'hongse', 'gongye', 'xiangcun', 'qita'] as const
export type Slug = (typeof scenicCategorySlugs)[number]

export type ScenicCategoryIconAssets = {
  svg: string
  svgRaw: string
  png32: string
  png48: string
}

export const slugToCategory: Record<Slug, string> = {
  shanshui: '自然山水',
  renwen: '历史人文',
  leyuan: '主题乐园',
  hongse: '红色旅游',
  gongye: '工业旅游',
  xiangcun: '乡村旅游',
  qita: '其他综合'
}

export const categoryToSlug: Readonly<Record<string, Slug>> = {
  自然山水: 'shanshui',
  历史人文: 'renwen',
  主题乐园: 'leyuan',
  红色旅游: 'hongse',
  工业旅游: 'gongye',
  乡村旅游: 'xiangcun',
  其他综合: 'qita',
  红色: 'hongse',
  工业: 'gongye',
  乡村: 'xiangcun',
  其他: 'qita'
}

const iconAssets: Record<Slug, ScenicCategoryIconAssets> = {
  shanshui: { svg: shanshuiSvg, svgRaw: shanshuiSvgRaw, png32: shanshuiPng32, png48: shanshuiPng48 },
  renwen: { svg: renwenSvg, svgRaw: renwenSvgRaw, png32: renwenPng32, png48: renwenPng48 },
  leyuan: { svg: leyuanSvg, svgRaw: leyuanSvgRaw, png32: leyuanPng32, png48: leyuanPng48 },
  hongse: { svg: hongseSvg, svgRaw: hongseSvgRaw, png32: hongsePng32, png48: hongsePng48 },
  gongye: { svg: gongyeSvg, svgRaw: gongyeSvgRaw, png32: gongyePng32, png48: gongyePng48 },
  xiangcun: { svg: xiangcunSvg, svgRaw: xiangcunSvgRaw, png32: xiangcunPng32, png48: xiangcunPng48 },
  qita: { svg: qitaSvg, svgRaw: qitaSvgRaw, png32: qitaPng32, png48: qitaPng48 }
}

export function getCategorySlug(category: string): Slug {
  return categoryToSlug[category.trim()] ?? 'qita'
}

export function getCategoryName(slug: Slug): string {
  return slugToCategory[slug] ?? slugToCategory.qita
}

export function getCategoryIcon(slug: Slug): ScenicCategoryIconAssets {
  return iconAssets[slug] ?? iconAssets.qita
}
