import * as React from 'react'
import { createRoot } from 'react-dom/client'
import { Showcase, Icon } from './Showcase'
createRoot(document.getElementById('root')!).render(
  <main className="standalone">
    <header>
      <b>
        <Icon n={10} /> LARIX · 미디어아트관
      </b>
      <span>모의 자료</span>
    </header>
    <div className="pageTitle">
      <h1>전시관 시연</h1>
    </div>
    <div className="demoNote">가상 전시관 4개 공간 · 서버 연결 없이 작동합니다.</div>
    <Showcase />
    <footer>법정 소방설비의 경보를 따르세요.</footer>
  </main>,
)
