"""Sample risk calculations; Decimal arithmetic with explicit domains."""
from decimal import Decimal as D
from . import number, nonnegative, positive


def drawdowns(values):
    """Peak-to-trough path; use flow-adjusted wealth indices for investment performance."""
    values = [nonnegative(v) for v in values]
    if not values:
        raise ValueError('Wealth series required')
    peak = positive(values[0]); result=[]
    for value in values:
        peak=max(peak,value); result.append(value/peak-1)
    return result


def recovery(loss):
    """Loss fraction in [0,1); total loss has no finite recovery."""
    loss = nonnegative(loss)
    return 1 / positive(1-loss) - 1


def volatility(returns, periods_per_year):
    """Sample volatility (ddof=1), equally spaced observations of one frequency."""
    values = list(map(number, returns))
    if len(values)<2 or any(v < -1 for v in values):
        raise ValueError('At least two valid return observations required')
    mean=sum(values,D(0))/len(values)
    variance=sum(((v-mean)**2 for v in values),D(0))/(len(values)-1)
    return (variance*positive(periods_per_year)).sqrt()


def sharpe(annual_return, annual_risk_free, annual_volatility):
    """Inputs annualized on the same basis; zero volatility is undefined."""
    return (number(annual_return)-number(annual_risk_free))/positive(annual_volatility)


def weights(values):
    values=list(map(nonnegative,values))
    if not values or abs(sum(values,D(0))-1) > D('1e-20'):
        raise ValueError('Long-only weights must sum to one')
    return values


def portfolio_risk(allocation, covariance):
    """Symmetric positive-semidefinite covariance on a consistent return basis.

    Returns variance, volatility, marginal and component volatility contributions.
    A zero-risk portfolio has undefined marginal contributions (None).
    """
    w=weights(allocation); matrix=[list(map(number,row)) for row in covariance]; n=len(w)
    if len(matrix)!=n or any(len(row)!=n for row in matrix):
        raise ValueError('Covariance dimensions differ from weights')
    if any(matrix[i][j]!=matrix[j][i] for i in range(n) for j in range(n)):
        raise ValueError('Covariance must be symmetric')
    # Decimal LDL decomposition validates semidefiniteness, including zero pivots.
    lower=[[D(0)]*n for _ in range(n)]; pivots=[]
    for i in range(n):
        pivot=matrix[i][i]-sum((lower[i][k]**2*pivots[k] for k in range(i)),D(0))
        if pivot < 0:
            raise ValueError('Covariance must be positive semidefinite')
        pivots.append(pivot); lower[i][i]=D(1)
        for j in range(i+1,n):
            residual=matrix[j][i]-sum((lower[j][k]*lower[i][k]*pivots[k] for k in range(i)),D(0))
            if not pivot and residual:
                raise ValueError('Covariance must be positive semidefinite')
            lower[j][i]=residual/pivot if pivot else D(0)
    product=[sum((matrix[i][j]*w[j] for j in range(n)),D(0)) for i in range(n)]
    variance=sum((w[i]*product[i] for i in range(n)),D(0)); sigma=variance.sqrt()
    marginal=[v/sigma for v in product] if sigma else None
    component=[w[i]*marginal[i] for i in range(n)] if sigma else None
    return dict(variance=variance,volatility=sigma,marginal=marginal,component=component)


def hhi(allocation):
    """Long-only Herfindahl index, with weights normalized to one."""
    return sum((w*w for w in weights(allocation)),D(0))


def tracking_error(actual, benchmark, periods_per_year):
    """Sample standard deviation of paired active returns, annualized."""
    a=list(map(number,actual)); b=list(map(number,benchmark))
    if len(a)!=len(b) or len(a)<2 or any(v < -1 for v in a+b):
        raise ValueError('Aligned valid return series required')
    delta=[x-y for x,y in zip(a,b)]; mean=sum(delta,D(0))/len(delta)
    return (sum(((v-mean)**2 for v in delta),D(0))/(len(delta)-1)*positive(periods_per_year)).sqrt()
