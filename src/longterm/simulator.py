"""Deterministic monthly synthetic economy. Never emits live data or user policy."""
from decimal import Decimal as D
from src.services.general_ledger import GeneralLedger
from src.services.fund_flow import UnifiedLedger
from src.providers.contracts import MarketFact


def simulate_ten_years(db):
    """120 months: income, card spending, repayment, refund, fund purchase and dividend.

    Separate synthetic market path includes bull/bear/crash months and unemployment.
    This is an accounting/market fixture, not a claim of full live CIO end-to-end coverage.
    """
    ledger=GeneralLedger(db);unified=UnifiedLedger(db);market=[];price=D(100);income=D(0);consumption=D(0);refunds=D(0);dividends=D(0)
    scope='MOCK:TEN_YEAR_SIMULATOR'

    def post(month,kind,value,debit,credit,reference):
        year=2015+month//12;number=month%12+1;when=f'{year:04d}-{number:02d}-01T12:00:00+00:00'
        event=dict(event_type=kind,amount=str(value),currency='CNY',occurred_at=when,merchant='SYNTHETIC')
        ref=f'sim:{month}:{reference}'
        providers=('MOCK_NOTIFICATION','MOCK_EMAIL','MOCK_STATEMENT') if kind=='CARD_EXPENSE' else ('MOCK_SIMULATOR',)
        for provider in providers:
            result=ledger.ingest(scope,provider,ref,event,ref)
        # Keep the synthetic scenario on the same relation bridge as real
        # imports. This makes simulator output exercise journal + fund-flow
        # invariants without inventing platform/account identities.
        unified.post_imported_transaction(result['transaction_id'], debit, credit, confirmed=True)

    post(0,'OPENING_ASSET',D(100000),'ASSET:cash','EQUITY:opening','opening')
    for month in range(120):
        salary=D(0) if month in range(57,63) else D(10000)+D(month//12)*100
        spend=D(4000)+(D(20000) if month in (40,80) else 0)
        if salary:post(month,'INCOME',salary,'ASSET:cash','INCOME:salary','income')
        post(month,'CARD_EXPENSE',spend,'EXPENSE:consumption','LIABILITY:card','consumption')
        post(month,'CARD_REPAYMENT',spend,'LIABILITY:card','ASSET:cash','repayment')
        if month%6==0:
            post(month,'CASH_REFUND',D(100),'ASSET:cash','EXPENSE:consumption','refund');refunds+=100
        post(month,'FUND_PURCHASE',D(500),'ASSET:fund','ASSET:cash','fund')
        post(month,'DIVIDEND',D(20),'ASSET:cash','INCOME:dividend','dividend')
        income+=salary;consumption+=spend;dividends+=20
        shock=D('-.5') if month==60 else D('-.3') if month==35 else D('-.2') if month==90 else D('-.01') if month%24>17 else D('.012')
        price=(price*(1+shock)).quantize(D('.000001'))
        when=f'{2015+month//12:04d}-{month%12+1:02d}-01T18:00:00+00:00'
        market.append(MarketFact('MOCK_FUND',price,'CNY','MOCK_SIMULATOR',when,when,when,'MOCK','NAV'))
        statement=ledger.statement(scope,'CNY',when)
        if statement['consumption']!=consumption-refunds:raise AssertionError('Consumption doubled')
        if statement['liabilities']!=0:raise AssertionError('Repayment mismatch')
        if statement['net_worth_change']!=D(100000)+income+dividends-consumption+refunds:raise AssertionError('Net worth reconciliation failed')
    return dict(status='MOCK',months=120,statement=statement,market=market,
                scope=scope,opening_assets=D(100000),income=income,dividends=dividends,
                consumption=consumption,refunds=refunds)
