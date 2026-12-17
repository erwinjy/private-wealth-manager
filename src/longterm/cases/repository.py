"""Small manually verified seed, not a downloaded dataset or performance forecast.

Available time conservatively equals this verification session. Older backtests may
not use these newly curated results. Exact historical release metadata is future work.
"""
from dataclasses import asdict
from src.providers.contracts import utc
from .schema import InvestmentCase
from .applicability import score

VERIFIED_AT='2026-09-05T15:47:07+00:00'
CASES=(
    InvestmentCase('BERKSHIRE_2025','Berkshire Hathaway','1965–2025','SUCCESS','Long-horizon capital allocation',
        {'annual_gain':'0.197','sp500_with_dividends':'0.105'},
        ('patience','capital allocation'),('long horizon','cost discipline'),
        ('insurance float','operating businesses','tax structure'),('concentration without an edge','permanent loss'),
        ('https://www.berkshirehathaway.com/2025ar/2025ar.pdf',),VERIFIED_AT,VERIFIED_AT),
    InvestmentCase('INDEX_COST_2024','Vanguard / broad indexing','2024 expenses; 2025 SPIVA','SUCCESS','Broad low-cost indexing',
        {'index_expense_ratio':'0.0011','active_expense_ratio':'0.0059','spiva_large_cap_underperformance_2025':'0.79'},
        ('costs compound','benchmark discipline'),('diversification','low turnover'),
        ('US sample is not every jurisdiction','future relative performance is unknown'),('market drawdowns','benchmark mismatch'),
        ('https://corporate.vanguard.com/content/corporatesite/us/en/corp/articles/50-years-50-facts-indexing-since-1976.html',
         'https://www.spglobal.com/spdji/en/spiva/article/spiva-us/'),VERIFIED_AT,VERIFIED_AT),
    InvestmentCase('GPFG_2025','Norway GPFG','1998–2025','SUCCESS','Strategic allocation and governance',
        {'annual_return':'0.066','net_real_return':'0.043'},
        ('long-term governance','real purchasing power'),('policy benchmarks','risk budgets'),
        ('sovereign horizon','institutional access'),('liquidity mismatch','mechanical copying of weights'),
        ('https://www.nbim.no/en/news-and-insights/reports/2025/annual-report-2025/web-report-annual-report-2025/',),VERIFIED_AT,VERIFIED_AT),
    InvestmentCase('YALE_2025','Yale Endowment','FY2025 / ten years to 2025-06-30','SUCCESS','Goal-based multi-asset investing',
        {'fy2025_net_return':'0.111','ten_year_annualized_return':'0.094'},
        ('goals fund spending','long evaluation horizon'),('goal budgeting','diversification'),
        ('illiquid manager access','perpetual endowment'),('forced selling','private-asset liquidity'),
        ('https://news.yale.edu/2025/10/24/yale-reports-investment-return-fiscal-2025',),VERIFIED_AT,VERIFIED_AT),
    InvestmentCase('LTCM_1998','Long-Term Capital Management','1998','FAILURE','Leveraged convergence investing',{},
        ('leverage amplifies shocks','liquidity can disappear'),('cash reserve discipline','leverage limits'),
        ('institutional derivatives portfolio',),('leverage','liquidity mismatch','forced liquidation'),
        ('https://www.federalreserve.gov/boarddocs/testimony/1998/19981001.htm',),VERIFIED_AT,VERIFIED_AT),
)


def retrieve(as_of,applicability=None):
    """Unscored cases are educational only; never invent personal match scores."""
    result=[]
    for case in CASES:
        if utc(case.available_at)>utc(as_of):continue
        components=(applicability or {}).get(case.case_id)
        value=score(components) if components else None
        result.append(asdict(case)|dict(verified=True,applicability_score=str(value) if value is not None else '0',
            educational_only=value is None or value<60))
    return result
