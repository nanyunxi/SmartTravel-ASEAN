export type GuangxiCity = {
  key: string
  name: string
  polygon: string
  center: [number, number]
  label?: [number, number]
  leader?: string
}

export const GUANGXI_CITIES: GuangxiCity[] = [
  { key: 'baise', name: '百色', center: [62, 238], polygon: 'M12 176 L58 146 L104 158 L122 206 L108 254 L120 306 L76 332 L28 316 L10 268 L22 224 Z' },
  { key: 'hechi', name: '河池', center: [137, 122], polygon: 'M92 82 L132 62 L174 72 L194 108 L182 154 L150 180 L112 166 L88 132 Z' },
  { key: 'nanning', name: '南宁', center: [178, 241], polygon: 'M139 202 L178 190 L216 208 L226 246 L210 280 L174 292 L142 274 L132 238 Z' },
  { key: 'liuzhou', name: '柳州', center: [226, 158], polygon: 'M188 122 L220 108 L252 126 L266 162 L250 200 L218 214 L190 196 L178 158 Z' },
  { key: 'guilin', name: '桂林', center: [300, 91], polygon: 'M252 48 L286 30 L324 42 L350 72 L344 116 L314 142 L278 132 L250 104 L242 72 Z' },
  { key: 'hezhou', name: '贺州', center: [337, 155], polygon: 'M318 122 L344 116 L360 138 L354 172 L330 184 L312 164 Z' },
  { key: 'wuzhou', name: '梧州', center: [321, 211], polygon: 'M286 176 L318 166 L346 184 L354 218 L336 246 L304 250 L282 228 Z' },
  { key: 'beihai', name: '北海', center: [234, 316], polygon: 'M204 300 L232 292 L258 304 L266 326 L248 338 L216 336 L198 322 Z' },
  { key: 'fangchenggang', name: '防城港', center: [126, 315], label: [62, 319], leader: 'M76 315 L104 315', polygon: 'M98 298 L128 290 L150 302 L154 324 L134 336 L108 332 L94 318 Z' },
  { key: 'qinzhou', name: '钦州', center: [181, 311], polygon: 'M154 292 L180 282 L206 294 L214 316 L198 334 L170 336 L150 320 Z' },
  { key: 'guigang', name: '贵港', center: [254, 247], polygon: 'M226 216 L254 206 L280 222 L286 252 L270 278 L242 282 L222 264 Z' },
  { key: 'yulin', name: '玉林', center: [313, 276], polygon: 'M280 244 L310 232 L338 248 L348 278 L332 306 L302 314 L278 296 Z' },
  { key: 'laibin', name: '来宾', center: [208, 207], label: [174, 178], leader: 'M181 183 L198 196', polygon: 'M182 188 L208 180 L232 194 L238 216 L224 236 L202 240 L184 224 Z' },
  { key: 'chongzuo', name: '崇左', center: [117, 269], polygon: 'M78 222 L112 208 L142 226 L154 260 L142 292 L112 306 L84 294 L70 260 Z' }
]

export const GUANGXI_CITY_MAP = Object.fromEntries(GUANGXI_CITIES.map(city => [city.key, city])) as Record<string, GuangxiCity>
