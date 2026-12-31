This is a [Next.js](https://nextjs.org) project bootstrapped with [`create-next-app`](https://nextjs.org/docs/app/api-reference/cli/create-next-app).

## Getting Started

First, run the development server:

```bash
npm run dev
# or
yarn dev
# or
pnpm dev
# or
bun dev
```

Open [http://localhost:3000](http://localhost:3000) with your browser to see the result.

You can start editing the page by modifying `app/page.tsx`. The page auto-updates as you edit the file.

This project uses [`next/font`](https://nextjs.org/docs/app/building-your-application/optimizing/fonts) to automatically optimize and load [Geist](https://vercel.com/font), a new font family for Vercel.

## Learn More

To learn more about Next.js, take a look at the following resources:

- [Next.js Documentation](https://nextjs.org/docs) - learn about Next.js features and API.
- [Learn Next.js](https://nextjs.org/learn) - an interactive Next.js tutorial.

You can check out [the Next.js GitHub repository](https://github.com/vercel/next.js) - your feedback and contributions are welcome!

## Deploy on Vercel

The easiest way to deploy your Next.js app is to use the [Vercel Platform](https://vercel.com/new?utm_medium=default-template&filter=next.js&utm_source=create-next-app&utm_campaign=create-next-app-readme) from the creators of Next.js.

Check out our [Next.js deployment documentation](https://nextjs.org/docs/app/building-your-application/deploying) for more details.

## Forecast model

The 30/60/90-day storage forecast is a scikit-learn **Gradient Boosting** model trained on daily CDEC storage (sensor 15, 2000–2018) for the six reservoirs, one `GradientBoostingRegressor` per horizon. Features come from the last 365 days of storage: % full, 7/30/90-day and year-over-year change, time of year, reservoir size, and each reservoir's historical seasonal change. The trees are exported to `lib/forecastModel.json` and evaluated in TypeScript (`lib/forecast.ts`), so no Python server is needed.

Tested on 2021–2026 data the model never saw (mean absolute error, percentage points of capacity):

| Horizon | Gradient Boosting | No-change baseline | Previous linear model |
|---|---|---|---|
| 30 days | 4.9 | 9.0 | 10.3 |
| 60 days | 8.3 | 15.8 | 22.8 |
| 90 days | 10.3 | 21.0 | 37.1 |

Retrain with:

```bash
pip install -r ml/requirements.txt
python ml/train_forecast.py
```
