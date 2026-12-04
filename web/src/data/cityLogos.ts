import baise1024 from '@/assets/images/cities/city-baise-1024.png'
import baise512 from '@/assets/images/cities/city-baise-512.png'
import baise128 from '@/assets/images/cities/city-baise-128.png'
import beihai1024 from '@/assets/images/cities/city-beihai-1024.png'
import beihai512 from '@/assets/images/cities/city-beihai-512.png'
import beihai128 from '@/assets/images/cities/city-beihai-128.png'
import chongzuo1024 from '@/assets/images/cities/city-chongzuo-1024.png'
import chongzuo512 from '@/assets/images/cities/city-chongzuo-512.png'
import chongzuo128 from '@/assets/images/cities/city-chongzuo-128.png'
import fangchenggang1024 from '@/assets/images/cities/city-fangchenggang-1024.png'
import fangchenggang512 from '@/assets/images/cities/city-fangchenggang-512.png'
import fangchenggang128 from '@/assets/images/cities/city-fangchenggang-128.png'
import guigang1024 from '@/assets/images/cities/city-guigang-1024.png'
import guigang512 from '@/assets/images/cities/city-guigang-512.png'
import guigang128 from '@/assets/images/cities/city-guigang-128.png'
import guilin1024 from '@/assets/images/cities/city-guilin-1024.png'
import guilin512 from '@/assets/images/cities/city-guilin-512.png'
import guilin128 from '@/assets/images/cities/city-guilin-128.png'
import hechi1024 from '@/assets/images/cities/city-hechi-1024.png'
import hechi512 from '@/assets/images/cities/city-hechi-512.png'
import hechi128 from '@/assets/images/cities/city-hechi-128.png'
import hezhou1024 from '@/assets/images/cities/city-hezhou-1024.png'
import hezhou512 from '@/assets/images/cities/city-hezhou-512.png'
import hezhou128 from '@/assets/images/cities/city-hezhou-128.png'
import laibin1024 from '@/assets/images/cities/city-laibin-1024.png'
import laibin512 from '@/assets/images/cities/city-laibin-512.png'
import laibin128 from '@/assets/images/cities/city-laibin-128.png'
import liuzhou1024 from '@/assets/images/cities/city-liuzhou-1024.png'
import liuzhou512 from '@/assets/images/cities/city-liuzhou-512.png'
import liuzhou128 from '@/assets/images/cities/city-liuzhou-128.png'
import nanning1024 from '@/assets/images/cities/city-nanning-1024.png'
import nanning512 from '@/assets/images/cities/city-nanning-512.png'
import nanning128 from '@/assets/images/cities/city-nanning-128.png'
import qinzhou1024 from '@/assets/images/cities/city-qinzhou-1024.png'
import qinzhou512 from '@/assets/images/cities/city-qinzhou-512.png'
import qinzhou128 from '@/assets/images/cities/city-qinzhou-128.png'
import wuzhou1024 from '@/assets/images/cities/city-wuzhou-1024.png'
import wuzhou512 from '@/assets/images/cities/city-wuzhou-512.png'
import wuzhou128 from '@/assets/images/cities/city-wuzhou-128.png'
import yulin1024 from '@/assets/images/cities/city-yulin-1024.png'
import yulin512 from '@/assets/images/cities/city-yulin-512.png'
import yulin128 from '@/assets/images/cities/city-yulin-128.png'

export type CityLogo = {
  slug: string
  nameZh: string
  logo1024: string
  logo512: string
  logo128: string
}

export const cityLogos: CityLogo[] = [
  { slug: 'guilin', nameZh: '桂林', logo1024: guilin1024, logo512: guilin512, logo128: guilin128 },
  { slug: 'nanning', nameZh: '南宁', logo1024: nanning1024, logo512: nanning512, logo128: nanning128 },
  { slug: 'liuzhou', nameZh: '柳州', logo1024: liuzhou1024, logo512: liuzhou512, logo128: liuzhou128 },
  { slug: 'wuzhou', nameZh: '梧州', logo1024: wuzhou1024, logo512: wuzhou512, logo128: wuzhou128 },
  { slug: 'beihai', nameZh: '北海', logo1024: beihai1024, logo512: beihai512, logo128: beihai128 },
  { slug: 'fangchenggang', nameZh: '防城港', logo1024: fangchenggang1024, logo512: fangchenggang512, logo128: fangchenggang128 },
  { slug: 'qinzhou', nameZh: '钦州', logo1024: qinzhou1024, logo512: qinzhou512, logo128: qinzhou128 },
  { slug: 'guigang', nameZh: '贵港', logo1024: guigang1024, logo512: guigang512, logo128: guigang128 },
  { slug: 'yulin', nameZh: '玉林', logo1024: yulin1024, logo512: yulin512, logo128: yulin128 },
  { slug: 'baise', nameZh: '百色', logo1024: baise1024, logo512: baise512, logo128: baise128 },
  { slug: 'hezhou', nameZh: '贺州', logo1024: hezhou1024, logo512: hezhou512, logo128: hezhou128 },
  { slug: 'hechi', nameZh: '河池', logo1024: hechi1024, logo512: hechi512, logo128: hechi128 },
  { slug: 'laibin', nameZh: '来宾', logo1024: laibin1024, logo512: laibin512, logo128: laibin128 },
  { slug: 'chongzuo', nameZh: '崇左', logo1024: chongzuo1024, logo512: chongzuo512, logo128: chongzuo128 }
]

export function getCityLogo(slug: string) {
  return cityLogos.find(logo => logo.slug === slug)
}
