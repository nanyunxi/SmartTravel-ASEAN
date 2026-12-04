/**
 * 地级市实景图映射（目的地板块城市列表左侧图位）。
 *
 * 图位实际渲染尺寸 64×64（见 CityLogo 默认 size），圆角 12px。
 * 输出两档：128=渲染尺寸×2（DPR2）、192=渲染尺寸×3（DPR3），webp + jpg 兜底。
 * 素材来自桌面实景照片，按中心 1:1 裁切（山水保天空与主体、建筑保轮廓、标识保文字）。
 * 14 个地级市全部覆盖；若某市缺图，从本表移除条目即可自动回退到 cityLogos 插画。
 */
import nanning128Webp from '@/assets/images/cities/city-nanning-128.webp'
import nanning192Webp from '@/assets/images/cities/city-nanning-192.webp'
import liuzhou128Webp from '@/assets/images/cities/city-liuzhou-128.webp'
import liuzhou192Webp from '@/assets/images/cities/city-liuzhou-192.webp'
import guilin128Webp from '@/assets/images/cities/city-guilin-128.webp'
import guilin192Webp from '@/assets/images/cities/city-guilin-192.webp'
import wuzhou128Webp from '@/assets/images/cities/city-wuzhou-128.webp'
import wuzhou192Webp from '@/assets/images/cities/city-wuzhou-192.webp'
import beihai128Webp from '@/assets/images/cities/city-beihai-128.webp'
import beihai192Webp from '@/assets/images/cities/city-beihai-192.webp'
import fangchenggang128Webp from '@/assets/images/cities/city-fangchenggang-128.webp'
import fangchenggang192Webp from '@/assets/images/cities/city-fangchenggang-192.webp'
import guigang128Webp from '@/assets/images/cities/city-guigang-128.webp'
import guigang192Webp from '@/assets/images/cities/city-guigang-192.webp'
import yulin128Webp from '@/assets/images/cities/city-yulin-128.webp'
import yulin192Webp from '@/assets/images/cities/city-yulin-192.webp'
import baise128Webp from '@/assets/images/cities/city-baise-128.webp'
import baise192Webp from '@/assets/images/cities/city-baise-192.webp'
import hezhou128Webp from '@/assets/images/cities/city-hezhou-128.webp'
import hezhou192Webp from '@/assets/images/cities/city-hezhou-192.webp'
import laibin128Webp from '@/assets/images/cities/city-laibin-128.webp'
import laibin192Webp from '@/assets/images/cities/city-laibin-192.webp'
import chongzuo128Webp from '@/assets/images/cities/city-chongzuo-128.webp'
import chongzuo192Webp from '@/assets/images/cities/city-chongzuo-192.webp'
import qinzhou128Webp from '@/assets/images/cities/city-qinzhou-128.webp'
import qinzhou192Webp from '@/assets/images/cities/city-qinzhou-192.webp'
import hechi128Webp from '@/assets/images/cities/city-hechi-128.webp'
import hechi192Webp from '@/assets/images/cities/city-hechi-192.webp'
export type CityPhoto = {
  webp128: string
  webp192: string
  jpg128: string
  jpg192: string
  /** object-position 微调；默认 center（裁切已按主体居中） */
  position?: string
}

export const cityPhotos: Record<string, CityPhoto> = {
  nanning: { webp128: nanning128Webp, webp192: nanning192Webp, jpg128: nanning128Webp, jpg192: nanning192Webp },
  liuzhou: { webp128: liuzhou128Webp, webp192: liuzhou192Webp, jpg128: liuzhou128Webp, jpg192: liuzhou192Webp },
  guilin: { webp128: guilin128Webp, webp192: guilin192Webp, jpg128: guilin128Webp, jpg192: guilin192Webp },
  wuzhou: { webp128: wuzhou128Webp, webp192: wuzhou192Webp, jpg128: wuzhou128Webp, jpg192: wuzhou192Webp },
  beihai: { webp128: beihai128Webp, webp192: beihai192Webp, jpg128: beihai128Webp, jpg192: beihai192Webp },
  fangchenggang: { webp128: fangchenggang128Webp, webp192: fangchenggang192Webp, jpg128: fangchenggang128Webp, jpg192: fangchenggang192Webp },
  guigang: { webp128: guigang128Webp, webp192: guigang192Webp, jpg128: guigang128Webp, jpg192: guigang192Webp },
  yulin: { webp128: yulin128Webp, webp192: yulin192Webp, jpg128: yulin128Webp, jpg192: yulin192Webp },
  baise: { webp128: baise128Webp, webp192: baise192Webp, jpg128: baise128Webp, jpg192: baise192Webp },
  hezhou: { webp128: hezhou128Webp, webp192: hezhou192Webp, jpg128: hezhou128Webp, jpg192: hezhou192Webp },
  laibin: { webp128: laibin128Webp, webp192: laibin192Webp, jpg128: laibin128Webp, jpg192: laibin192Webp },
  chongzuo: { webp128: chongzuo128Webp, webp192: chongzuo192Webp, jpg128: chongzuo128Webp, jpg192: chongzuo192Webp },
  qinzhou: { webp128: qinzhou128Webp, webp192: qinzhou192Webp, jpg128: qinzhou128Webp, jpg192: qinzhou192Webp },
  hechi: { webp128: hechi128Webp, webp192: hechi192Webp, jpg128: hechi128Webp, jpg192: hechi192Webp }
}

export function getCityPhoto(slug: string): CityPhoto | undefined {
  return cityPhotos[slug]
}
