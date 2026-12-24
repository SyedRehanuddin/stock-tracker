import { useId } from 'react';

/** Original decorative product studies, not photographs or representations of retail products. */
export function ProductStudy({ productId }: { productId: string }) {
  const id = useId();
  const keyboard = productId.includes('KEYBOARD');
  const beacon = productId.includes('BEACON');
  return <svg viewBox="0 0 280 130" className={'dash-product-study' + (keyboard ? ' dash-study-keyboard' : '')} aria-hidden="true" focusable="false">
    <defs>
      <linearGradient id={id + '-body'} x1="0" y1="0" x2="1" y2="1"><stop stopColor="#536660" /><stop offset=".42" stopColor="#263832" /><stop offset="1" stopColor="#111d19" /></linearGradient>
      <linearGradient id={id + '-metal'} x1="0" y1="0" x2="1" y2="1"><stop stopColor="#d8e3df" /><stop offset=".45" stopColor="#a4b6ae" /><stop offset="1" stopColor="#61766c" /></linearGradient>
      <linearGradient id={id + '-light'} x1="0" y1="0" x2="0" y2="1"><stop stopColor="#e3ffb9" /><stop offset="1" stopColor="#69d8a0" /></linearGradient>
      <radialGradient id={id + '-shade'}><stop stopColor="#00190e" stopOpacity=".35" /><stop offset="1" stopColor="#00190e" stopOpacity="0" /></radialGradient>
    </defs>
    <ellipse cx="144" cy="114" rx={keyboard ? 108 : 66} ry="13" fill={'url(#' + id + '-shade)'} />
    {keyboard ? <g transform="translate(34 30) rotate(-7 105 40)">
      <rect x="0" y="7" width="214" height="77" rx="9" fill="#111d19" />
      <rect width="214" height="77" rx="9" fill={'url(#' + id + '-body)'} stroke="#83998d" strokeWidth=".8" />
      {Array.from({ length: 4 }, (_, row) => Array.from({ length: row === 3 ? 5 : 12 }, (_, col) => <rect key={row + '-' + col} x={9 + col * (row === 3 ? 17 : 16.5)} y={8 + row * 16} width={row === 3 && col === 4 ? 89 : 13} height="12" rx="2" fill={row === 0 && col === 0 ? '#6be9a7' : '#53675e'} stroke="#789185" strokeWidth=".5" />))}
      <path d="M11 74H201" stroke="#61d39a" strokeWidth="1.5" />
    </g> : beacon ? <g>
      <ellipse cx="140" cy="110" rx="39" ry="9" fill="#23372d" stroke="#6e8a7b" />
      <path d="M131 102V53H149V102Q140 108 131 102" fill={'url(#' + id + '-metal)'} />
      <path d="M109 50Q108 10 140 10Q172 10 171 50Z" fill={'url(#' + id + '-body)'} stroke="#83998d" strokeWidth="1" />
      <ellipse cx="140" cy="50" rx="31" ry="7" fill={'url(#' + id + '-light)'} />
      <path d="M115 31Q122 14 136 14" stroke="#b8c9c0" strokeWidth="1" fill="none" />
      <path d="M164 112Q183 119 201 111" fill="none" stroke="#668475" strokeWidth="1.5" />
    </g> : <g transform="rotate(16 140 64)">
      <path d="M104 53Q103 13 140 12Q177 13 176 53V86Q174 116 140 117Q106 116 104 86Z" fill={'url(#' + id + '-body)'} stroke="#83998d" strokeWidth="1" />
      <path d="M140 14V58M106 59Q140 64 174 59" fill="none" stroke="#81978b" strokeWidth=".8" />
      <rect x="136" y="29" width="8" height="21" rx="4" fill="#101f17" stroke="#92b7a1" strokeWidth=".7" />
      <path d="M140 33V44" stroke="#67e9a4" strokeWidth="2" />
      <path d="M112 44Q112 23 132 19" fill="none" stroke="#becfc5" strokeWidth="1" />
      <path d="M132 87V95M140 82V95M148 76V95" stroke="#6be9a7" strokeWidth="2.5" strokeLinecap="round" />
    </g>}
  </svg>;
}
