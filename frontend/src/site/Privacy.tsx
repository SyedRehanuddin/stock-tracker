import type { ReactNode } from 'react';
import { PlainPage } from './Frame';

const Part = ({ title, children }: { title: string; children: ReactNode }) => <section className="setting"><h2>{title}</h2><div>{children}</div></section>;
/** What the code really does (backend/app/tracker and backend/app/auth). Change this page together with it. */
export function Privacy() {
  return <PlainPage><h1 tabIndex={-1} className="headline">Privacy and terms</h1>
    <p className="lead">BuyYet is a free project made by one person. It has no ads, visits are only counted, and your details aren’t sold. This page says what it saves and what you can expect from it.</p>
    <Part title="What is saved"><ul className="dots">
      <li>Your email address, and your password in a scrambled form that nobody can read back.</li>
      <li>The products you watch or bought, your target prices, what you paid, your message choices, and your PIN code if you add one.</li>
      <li>Your Telegram chat number if you connect Telegram, and the messages sent to you.</li>
      <li>When you signed in, and scrambled forms of your email and internet address. They slow down anyone who guesses passwords or uses up the free limits, and are deleted after two to three days.</li>
      <li>How often the price services were used for you, so the free limits are shared fairly.</li>
      <li>The last day you opened your list. It only shows how many people use BuyYet.</li>
    </ul><p>It never asks for your name, phone number, street address or payment details.</p></Part>
    <Part title="Counting visits"><p>The site counts how many people come each day, and how often the home page, the demo, the sign-up page and public product pages are opened. It uses no cookie and no other company for that.</p><p>To count a person only once a day, it keeps a scrambled form of the internet address in its working memory until the day is over. That is never saved. Only the totals are.</p></Part>
    <Part title="Who else sees some of it"><ul className="dots">
      <li><b>Bright Data</b> looks up the prices. It gets the product, and nothing about you.</li>
      <li><b>Scrape.do</b>, <b>Clair</b>, <b>Amazon Scraper API</b> and <b>SerpApi</b> check a price for your area. They get the product and the PIN code, but not who asked. Scrape.do and SerpApi also read the first price of a new product, and step in when Bright Data doesn’t answer.</li>
      <li><b>Telegram</b> and <b>Brevo</b> deliver the messages. Brevo gets your email address for that. Both keep their own records of what they deliver. Brevo also notes when an email is opened and which link in it is pressed.</li>
      <li><b>Render</b> runs the site and <b>Neon</b> holds its database. Now and then a safety copy of the database is kept on the maker’s own computer.</li>
      <li><b>GitHub</b> takes the background off product photos and helps to start the price checks. It gets the photo, and nothing about you.</li>
      <li>Many product photos load straight from <b>Amazon</b> or <b>Flipkart</b>, so the shop can see that your browser asked for them.</li>
    </ul></Part>
    <Part title="In your browser"><p>One cookie keeps you signed in and safe from forged requests. Your browser also remembers light or dark, how you sort your list, and whether you were signed in.</p></Part>
    <Part title="Public links"><p>If you make a public link for a product, anyone with that link sees the product, its price and its price history. Your target, PIN code, email address and other products are never on it. You can stop sharing at any time.</p></Part>
    <Part title="Leaving"><p>Removing a product deletes its target and PIN code. You can disconnect Telegram or stop the emails in Settings.</p><p>You can delete your account in Settings. That erases your email address, password, products, targets, PIN codes, purchases, messages and Telegram chat number at once, and it can’t be undone. Your public links stop working. Prices of products stay, because they say nothing about you.</p><p>The safety copies can still hold your data after that. So can the messages that Telegram and Brevo already delivered.</p></Part>
    <Part title="What to expect"><p>If neither Telegram nor email is on, a product is only checked for 7 days after you add it. It stays on your list, and checks start again when you turn one on.</p><p>Prices are read a few times a day, so they can be late or wrong, and a message can fail to arrive. Always look at the price in the shop before you pay. BuyYet never buys anything for you.</p><p>It isn’t connected to Amazon or Flipkart. It is free, comes without a guarantee, and can change or stop. Please use it for your own shopping and don’t try to overload it.</p></Part>
    <Part title="Questions"><p>Ask on <a href="https://github.com/SyedRehanuddin/buyyet/issues" target="_blank" rel="noreferrer">GitHub</a>. Everyone can read what you write there, so leave out private details.</p><p className="small">Last changed on 26 December 2026.</p></Part>
  </PlainPage>;
}
