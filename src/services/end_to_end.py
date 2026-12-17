"""Provider-driven V1 pipeline. External adapters never bypass deterministic engines."""
from dataclasses import asdict
import json
from sqlalchemy import select
from src.longterm.ips import IPS
from src.longterm.risk_engine import assess
from src.longterm.decision_engine import decide
from src.longterm.versions import RevisionStore
from src.models.entities import PortfolioValuation,CanonicalTransaction
from src.reviews.decision_log import DecisionLog
from src.services.transaction_pipeline import TransactionPipeline
from src.services.valuation_v1 import MarketEvidenceStore,value_portfolio


class WealthPipeline:
    def __init__(self,db,*,market_provider,email_provider,news_provider,llm_provider):
        self.db=db;self.market_provider=market_provider;self.email_provider=email_provider
        self.news_provider=news_provider;self.llm_provider=llm_provider;self.transactions=TransactionPipeline(db)

    def run(self,scope,as_of,base_currency,positions,risk_facts,symbol_days,*,confirmed_transactions=(),freeze=False,cases=()):
        """Run one truthful cycle. No user confirmation means no transaction posting or execution."""
        stages={};mail=self.email_provider.collect(None);stages['collection']=mail.status
        imports=[]
        if mail.status=='CONNECTED':
            for message in mail.facts:
                imports.append(self.transactions.collect_message(scope,message['provider'],message['message_id'],
                    message.get('subject','')+'\n'+message['text'],message['received_at']))
        stages['parse_dedup_classify']='COMPLETE' if mail.status=='CONNECTED' else mail.status
        for transaction_id in confirmed_transactions:
            self.transactions.ledger.approve_transaction(transaction_id)
            self.transactions.post_confirmed(transaction_id)
        stages['general_ledger']='COMPLETE' if confirmed_transactions else 'WAITING_FOR_CONFIRMATION'
        store=MarketEvidenceStore(self.db);facts=[]
        for symbol,day in symbol_days.items():
            result=self.market_provider.fetch(symbol,day)
            for fact in result.facts:store.add(fact);facts.append(fact)
        stages['market_data']='COMPLETE' if facts else 'DISCONNECTED'
        valuation_id=value_portfolio(self.db,scope,as_of,base_currency,positions,store)
        with self.db.session() as s:valuation=s.get(PortfolioValuation,valuation_id)
        stages['valuation']=valuation.status
        active=RevisionStore(self.db).active('IPS')
        if not active:
            return dict(status='REVIEW_REQUIRED',stages=stages,imports=imports,reason='IPS_UNCONFIRMED',valuation_id=valuation_id)
        ips=IPS.from_dict(active['payload'])
        # Every IPS generation, including legacy custom keys, shares the same
        # valuation truth gate. Caller-supplied allocations cannot bypass a
        # missing or stale real position valuation.
        risk_facts=dict(risk_facts)
        if valuation.status!='VERIFIED':
            risk_facts['status']='UNKNOWN'
            risk_facts['coverage_complete']=False
            risk_facts['strategic_ready']=False
        from src.longterm.strategy_blueprint import TOP_LEVEL_LABELS
        if set(ips.target_allocation)==set(TOP_LEVEL_LABELS):
            from src.services.strategic_evidence import StrategicEvidenceStore
            evidence_store=StrategicEvidenceStore(self.db)
            for symbol,position in positions.items():
                metadata=position.get('metadata',{})
                if metadata.get('verified') is True:
                    evidence_store.append(symbol,metadata)
            paired=RevisionStore(self.db).active_policy()
            strategy=paired['strategy'] if paired else None
            risk_facts['strategy_blueprint']=strategy['payload'] if strategy else {}
            risk_facts['strategic_holdings']=[dict(symbol=c['symbol'],value=c.get('value'),
                metadata=evidence_store.at(c['symbol'],as_of)) for c in json.loads(valuation.components_json)]
            if valuation.status!='VERIFIED':risk_facts['coverage_complete']=False
        risk=assess(ips,risk_facts);stages['risk']='COMPLETE'
        news=self.news_provider.search(ips.primary_goal,as_of);stages['research']=news.status
        research=[row for row in news.facts if isinstance(row,dict)] if news.status=='CONNECTED' else []
        proposal=decide(ips,risk_facts,facts,as_of,research=research,cases=cases)
        # LLM receives public deterministic facts and may add prose. It cannot change action or numbers.
        narrative=self.llm_provider.propose({'proposal':proposal,'risk':risk});stages['ai']=narrative.status
        from src.longterm.policy_engine import validate_narrative
        checked=validate_narrative(narrative.facts[0],proposal) if narrative.facts else None
        decision_id=DecisionLog(self.db).freeze(as_of,proposal,{'valuation_id':valuation_id,'risk':risk}) if freeze else None
        stages['action_center']='FROZEN' if decision_id else 'PROPOSAL'
        stages['outcome_review']='SCHEDULED' if decision_id else 'NOT_SCHEDULED'
        return dict(status=proposal['action'],stages=stages,imports=imports,valuation_id=valuation_id,
                    risk=risk,proposal=proposal,narrative=checked,decision_id=decision_id)
