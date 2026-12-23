'use client';

import Link from 'next/link';
import { Site, Header } from '@/components/os/kit';

/* /cases/la-fam: the La Fam Amsterdam case study. Numbers come from the store's own Shopify
   order data as read on 11 December 2026 (see the Tryon Scoreboard); update the constants
   below when the windows are re-read. */

const CSS = `
.os .case{max-width:820px;margin:0 auto}
.os .logos{display:flex;align-items:center;gap:20px;margin-bottom:56px}
.os .logos .x{font-size:1.6rem;color:var(--mute);font-weight:300}
.os .stats{display:grid;grid-template-columns:repeat(3,1fr);border-top:1px solid var(--rule);border-bottom:1px solid var(--rule);margin:56px 0 0}
.os .stat{padding:28px 24px 26px 0;border-right:1px solid var(--rule);margin-right:24px}
.os .stat:last-child{border-right:0;margin-right:0;padding-right:0}
.os .stat .n{font-family:var(--f-display),system-ui;font-weight:500;font-size:clamp(1.75rem,1.3rem + 2vw,2.5rem);letter-spacing:-.04em;line-height:1;white-space:nowrap}
.os .stat .n.b{color:var(--accent)}
.os .stat .k{margin-top:10px;font-size:.9375rem;line-height:1.35;color:var(--ink2)}
.os .story h2{font-size:clamp(1.5rem,1.2rem + 1.2vw,2rem);letter-spacing:-.025em;margin:48px 0 14px}
.os .story p{color:var(--ink2);max-width:62ch;margin:0 0 16px;font-size:1.0625rem;line-height:1.65}
.os .story p b{color:var(--ink);font-weight:600}
.os .pull{border-left:3px solid var(--accent);padding-left:20px;margin:28px 0;font-size:1.3rem;line-height:1.4;color:var(--ink);font-weight:500;max-width:40ch;font-family:var(--f-display),system-ui}
.os .row{display:grid;grid-template-columns:200px 1fr 1fr 1fr;align-items:center;border-top:1px solid var(--rule);padding:22px 0}
.os .row:last-of-type{border-bottom:1px solid var(--rule)}
.os .lab{font-weight:600;line-height:1.2;color:var(--ink)}
.os .lab small{display:block;font-size:.875rem;font-weight:400;color:var(--mute);margin-top:2px}
.os .rn{font-family:var(--f-display),system-ui;font-weight:500;font-size:clamp(1.6rem,1.2rem + 1.8vw,2.4rem);letter-spacing:-.04em;line-height:1}
.os .row.on .rn{color:var(--accent)}
.os .rk{font-size:.875rem;color:var(--ink2);margin-top:4px}
.os .src{font-size:.875rem;color:var(--mute);margin-top:14px;max-width:70ch}
@media(max-width:640px){.os .stats{grid-template-columns:1fr}.os .stat{border-right:0;margin-right:0;padding-right:0;border-bottom:1px solid var(--rule)}.os .stat:last-child{border-bottom:0}
.os .row{grid-template-columns:1fr 1fr;gap:14px 10px}.os .lab{grid-column:1/-1}}
`;

const BEFORE = { label: '65 days before', dates: '2 Aug – 5 Oct', orders: '979', returns: '45', rate: '4.6%' };
const AFTER = { label: '65 days with Tryon', dates: '6 Oct – 9 Dec', orders: '2,082', returns: '44', rate: '2.1%' };

function Row({ r, on }: { r: typeof BEFORE; on?: boolean }) {
  return (
    <div className={`row${on ? ' on' : ''}`}>
      <div className="lab">{r.label}<small>{r.dates}</small></div>
      <div><div className="rn">{r.orders}</div><div className="rk">orders</div></div>
      <div><div className="rn">{r.returns}</div><div className="rk">returns</div></div>
      <div><div className="rn">{r.rate}</div><div className="rk">return rate</div></div>
    </div>
  );
}

export default function LaFamCasePage() {
  return (
    <Site active="/cases/la-fam">
      <style dangerouslySetInnerHTML={{ __html: CSS }} />
      <section className="sec" style={{ paddingBottom: 0 }}>
        <div className="wrap"><div className="case">
          <div className="logos rv">
            <img src="/tryon_logo.png" alt="Tryon" style={{ height: 30, width: 'auto' }} />
            <span className="x">×</span>
            <img src="/partners/lafam.webp" alt="La Fam Amsterdam" style={{ height: 70, width: 'auto' }} />
          </div>
          <p className="eb rv">Case study · Amsterdam</p>
          <h1 className="h1 rv" style={{ marginTop: 16, maxWidth: '16ch' }}>Twice the orders<br />the same number of returns</h1>
          <p className="lede rv" style={{ marginTop: 18, fontSize: '1.25rem' }}>How La Fam Amsterdam halved its return rate in 65 days with one button on the product page.</p>

          <div className="stats rv" aria-label="Headline numbers">
            <div className="stat"><div className="n b">4.6% → 2.1%</div><div className="k">return rate, whole store, in 65 days</div></div>
            <div className="stat"><div className="n">2,150</div><div className="k">shoppers used the size finder, no marketing</div></div>
            <div className="stat"><div className="n b">+20%</div><div className="k">order value for shoppers who used Tryon</div></div>
          </div>
        </div></div>
      </section>

      <section className="sec" style={{ paddingTop: 56, paddingBottom: 0 }}>
        <div className="wrap"><article className="case story">
          <h2 style={{ marginTop: 0 }}>A hoodie that sits wrong goes back</h2>
          <p>La Fam is a streetwear brand from Amsterdam: hoodies, longsleeves and tees, sold through its own webshop to people who care about how a hoodie sits. That is also the catch. You cannot try it on through a screen, so you guess, and when the guess is wrong the parcel goes back.</p>
          <p>Before October, about one in twenty La Fam orders came back. That is not unusual for fashion. But every return is a parcel that travels twice, a product that is hard to sell again at full price, and a customer who did not get what they wanted.</p>

          <h2>One button, seven questions</h2>
          <p>On 6 October 2026, La Fam added a Find my size button to every product page. No campaign, no banner, no email. The button asks seven quick questions: how tall you are, what you weigh, your age, roughly how your body is built, and whether you like your clothes tight or loose. No tape measure, no account. Thirty seconds later you get one size, with a score for how sure we are, based on La Fam's own size chart. One more tap and it is in the cart.</p>
          <p>In the first 65 days, 2,150 shoppers opened it on their own. Eight in ten finished the questions and got a size.</p>
          <p className="pull">Shoppers who used the size finder spent 20% more per order than the rest of the store.</p>

          <h2>What happened to returns</h2>
          <p>La Fam had connected its orders in August, so we can compare like with like: the 65 days before the button, and the 65 days with it. Every sales channel is in, and a cancelled order is not counted as a return.</p>
          <div aria-label="Returns before and after">
            <Row r={BEFORE} />
            <Row r={AFTER} on />
          </div>
          <p className="src">Source: La Fam's own Shopify order data, read by Tryon on 11 December 2026. Returns keep arriving for a few weeks after an order, so both numbers will creep up a little; the gap between them stays.</p>
          <p style={{ marginTop: 24 }}>Twice the orders, the same number of returns. If the store had kept returning at the old rate, those 2,082 orders would have produced about 96 returns. It produced 44.</p>

          <h2>What 50 returns that never happened are worth</h2>
          <p>Not all of those orders went through the size finder, so we do not claim the whole drop as ours. But the drop is real, and it is worth putting in plain terms.</p>
          <p><b>Money.</b> The average returned order at La Fam is worth around €125. Roughly 50 avoided returns is about €6,500 of merchandise that stayed sold instead of coming back to be checked, repacked and discounted.</p>
          <p><b>Work.</b> Every return is a parcel someone opens, inspects, folds and puts back on the shelf, and a refund someone processes. Fifty fewer of those in two months, for a small team, is a week of work that did not happen.</p>
          <p><b>CO₂.</b> A return is a parcel that travels twice. Counting both legs and the handling in between, we use about 5 kg of CO₂ per return. Fifty avoided returns is about a quarter of a tonne, in 65 days, from one button on one webshop. For every 1,000 orders La Fam ships, that is roughly 150 kg of CO₂ that is not emitted.</p>
          <p className="pull">A quarter tonne of CO₂ and €6,500 of product, kept off the road by seven questions.</p>

          <h2>What&rsquo;s next at La Fam</h2>
          <p>La Fam is the first brand running Tryon&rsquo;s 3D try-on, in beta. One photo becomes your body; the hoodie is draped on it with real fabric; you rotate, zoom and switch size on yourself, not on a model.</p>
        </article></div>
      </section>

      <section className="sec" style={{ borderTop: '1px solid var(--rule)', background: 'var(--tint)' }}>
        <div className="wrap">
          <Header eyebrow="Your turn" title="Let your own orders decide" line="One brand, one month, no cost. Tryon next to whatever you run today, traffic split, and four numbers from your own orders: how many shoppers used it, what they spent, what came back, and how often people ordered two sizes." />
          <div className="rv" style={{ display: 'flex', justifyContent: 'center', gap: 12, flexWrap: 'wrap' }}>
            <Link href="/book" className="btn btn-p">Start a pilot</Link>
            <Link href="/product" className="btn btn-s">Products</Link>
          </div>
        </div>
      </section>
    </Site>
  );
}
