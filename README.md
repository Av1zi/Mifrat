<div align="center">

# Mifrat · מפרט

**Compare PC part prices across Israeli stores, and plan a build that fits together.**

<p dir="rtl">השוואת מחירי רכיבי מחשב מחנויות בישראל, ותכנון מפרט מחשב שמתאים.</p>

### [Open mifrat.me →](https://mifrat.me)

<a href="https://mifrat.me">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/home-dark.webp">
    <img src="docs/images/home-light.webp" alt="The Mifrat home page: a search box next to a sample PC build with the cheapest store for each part" width="900">
  </picture>
</a>

</div>

## What is this?

The same graphics card can cost hundreds of shekels more in one Israeli store
than in another. Mifrat puts the prices side by side, so you can see who sells
each part for less.

Think of it as [PCPartPicker](https://pcpartpicker.com), but for stores in
Israel. It is free, works in Hebrew and English, and needs no account. Mifrat
doesn't sell anything: when you find a part you like, it sends you to the store.

## Compare prices

Every part has one page with each store's price, stock and price history.
If a store publishes a VAT-free Eilat price, you see that too.

<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/product-dark.webp">
  <img src="docs/images/product-light.webp" alt="A graphics card's page, with regular and Eilat prices from Ivory, TMS and 1PC" width="900">
</picture>
</p>

## Plan a whole PC

Pick your parts, and Mifrat finds the cheapest store for each one, adds up the
total, estimates the power draw and warns you about parts that don't fit
together. Then share the whole list with a short link.

<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/build-dark.webp">
  <img src="docs/images/build-light.webp" alt="A full PC build with a price and store for every part, a compatibility check and the total" width="900">
</picture>
</p>

You can also compare parts side by side, browse recent price drops and save
parts for later.

> The pictures are from December 31, 2026, so prices on the site will differ.
> Always check the final price and the fit in the store before you buy.

## Which stores?

| Store | Status |
|---|---|
| Ivory | Prices updated daily |
| TMS | Prices updated daily |
| 1PC | Prices updated daily |
| YahavPC | Paused, not on the site right now |
| KSP | Paused, not on the site right now |

## How it works

1. **Collect.** Every night, small programs read the prices on the stores' websites.
2. **Match.** Stores name the same part differently, so Mifrat works out which
   listings are really the same product.
3. **Publish.** The new prices go up on [mifrat.me](https://mifrat.me).

## Scraping rules

We try to be a polite guest: we read slowly, at night, and stop when a store
blocks us. We never use proxies or try to get around a block. If you run a store
and want your listings removed, [email us](mailto:mifrat@proton.me) and we will
take them down. The [full rules](docs/scraping.md#scraping-rules) are written down
for anyone working on the code.

## Something wrong?

Found a wrong price or a missing spec, or have an idea? Use the report buttons on
the site or [open an issue](https://github.com/Av1zi/Mifrat/issues), in Hebrew or
English. For security problems, please [report privately](SECURITY.md).

If Mifrat saved you some money, you can [buy me a coffee](https://ko-fi.com/avizi).

## For developers

To run the site on your computer, you need Node.js 22.12 or newer. The prices are
already in the repository, so there is nothing else to set up.

```bash
git clone https://github.com/Av1zi/Mifrat.git
cd Mifrat
npm --prefix site ci
npm --prefix site run dev
```

| I want to | Read |
|---|---|
| Help out | [Contributing](CONTRIBUTING.md) |
| Understand how it all fits together | [Project overview](PROJECT_OVERVIEW.md) |
| Find the guide for one part of the code | [Documentation map](docs/README.md) |
| Work on it with an AI agent | [AGENTS.md](AGENTS.md), the README for agents |

Mifrat is open source under the [GPL-3.0 license](LICENSE).
