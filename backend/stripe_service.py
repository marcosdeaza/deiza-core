"""
Stripe integration for Deiza — plans v4 (20-nov-2026).

Personal plans (Friend, Signet, Ultra) are monthly or yearly subscriptions that renew on their own
and can be cancelled at any time from the billing portal (no commitment: the plan stays until the
end of the paid period). Team plans (Team, Company) are monthly subscriptions priced per person.
Gifts stay one-time payments of 30 days.

Prices are resolved by Stripe lookup key, so no price id lives in the code or the env:
  deiza_<plan>_monthly · deiza_<plan>_yearly · deiza_<plan>_gift      (friend, signet, ultra)
  deiza_team_monthly · deiza_company_monthly                          (per person)

Required env vars: STRIPE_SECRET_KEY, STRIPE_PUBLIC_KEY, STRIPE_WEBHOOK_SECRET, FRONTEND_URL.
"""

import os
import threading
import time
import logging
import stripe

logger = logging.getLogger(__name__)

STRIPE_PUBLIC_KEY = os.environ.get('STRIPE_PUBLIC_KEY', '')
PLAN_DURATION_DAYS = int(os.environ.get('PLAN_DURATION_DAYS', '30'))
FRONTEND_URL = os.environ.get('FRONTEND_URL', 'https://deiza.org')

PERSONAL_PLANS = ('friend', 'signet', 'ultra')
TEAM_PLANS = ('team', 'company')
PAID_PLANS = PERSONAL_PLANS + TEAM_PLANS
GIFT_PLANS = PERSONAL_PLANS
TEAM_SEATS = {'team': (2, 50), 'company': (3, 200)}

# Old one-time prices (plans v3). Kept so a late webhook for them still activates the right plan.
LEGACY_PRICES = {
    k: v for k, v in ((os.environ.get('STRIPE_LEGACY_PRICE_FRIEND', ''), 'friend'),
                      (os.environ.get('STRIPE_LEGACY_PRICE_SIGNET', ''), 'signet')) if k
}


def _init_stripe():
    key = os.environ.get('STRIPE_SECRET_KEY', '')
    if not key:
        raise ValueError('STRIPE_SECRET_KEY not set in environment')
    stripe.api_key = key


_price_cache = {'at': 0.0, 'by_key': {}, 'by_id': {}}


def _prices():
    """lookup_key -> price and price id -> (plan, kind). fast checkout v2: once loaded, a stale cache is
    served at once and refreshed in the background (a cold load costs ~1 s of Stripe calls per worker)."""
    if _price_cache['by_key']:
        if time.time() - _price_cache['at'] >= 600 and _price_refresh.acquire(blocking=False):
            def _bg():
                try:
                    _load_prices()
                except Exception:
                    pass
                finally:
                    _price_refresh.release()
            threading.Thread(target=_bg, daemon=True).start()
        return _price_cache
    return _load_prices()


_price_refresh = threading.Lock()


def _load_prices():
    _init_stripe()
    keys = [f'deiza_{p}_{k}' for p in PERSONAL_PLANS for k in ('monthly', 'yearly', 'gift')]
    keys += [f'deiza_{p}_monthly' for p in TEAM_PLANS]
    by_key, by_id = {}, {}
    for i in range(0, len(keys), 10):
        for pr in stripe.Price.list(lookup_keys=keys[i:i + 10], active=True, limit=10).data:
            by_key[pr.lookup_key] = pr
            _, plan, kind = pr.lookup_key.split('_', 2)
            by_id[pr.id] = (plan, kind)
    _price_cache.update(at=time.time(), by_key=by_key, by_id=by_id)
    return _price_cache


def price_for(plan_key: str, kind: str):
    pr = _prices()['by_key'].get(f'deiza_{plan_key}_{kind}')
    if not pr:
        raise ValueError(f'No Stripe price for {plan_key}/{kind}')
    return pr


def plan_for_price(price_id: str):
    """(plan_key, kind) for a price id, or (None, None)."""
    if price_id in LEGACY_PRICES:
        return LEGACY_PRICES[price_id], 'gift'
    return _prices()['by_id'].get(price_id, (None, None))


def get_plan_from_price(price_id: str) -> str:
    return plan_for_price(price_id)[0] or 'free'


# Kept for the old import in the webhook's safety check
class _PriceToPlan(dict):
    def get(self, k, default=None):
        return plan_for_price(k)[0] or default


PRICE_TO_PLAN = _PriceToPlan()


def _customer_for(user_email: str, user_id: int, existing: str = None) -> str:
    _init_stripe()
    if existing:
        try:
            c = stripe.Customer.retrieve(existing)
            if not getattr(c, 'deleted', False):
                return c.id
        except Exception:
            pass
    found = stripe.Customer.search(query=f"metadata['deiza_user_id']:'{int(user_id)}'").data
    if found:
        return found[0].id
    return stripe.Customer.create(email=user_email, metadata={'deiza_user_id': str(user_id)}).id


def create_checkout_session(user_email: str, plan_key: str, user_id: int, interval: str = 'monthly',
                            seats: int = None, customer_id: str = None, team_name: str = None) -> str:
    """Subscription checkout. Personal plans: monthly or yearly. Team plans: monthly, per person."""
    _init_stripe()
    if plan_key not in PAID_PLANS:
        raise ValueError(f'Unknown plan: {plan_key}')
    team = plan_key in TEAM_PLANS
    kind = 'monthly' if team else ('yearly' if interval == 'yearly' else 'monthly')
    price = price_for(plan_key, kind)
    # fast checkout: no customer lookup before paying (the search API is slow). A known customer is
    # reused; otherwise Checkout creates it with the email and the webhook stores its id.
    who = {'customer': customer_id} if customer_id else {'customer_email': user_email}
    meta = {'user_id': str(user_id), 'plan_key': plan_key, 'interval': kind}
    line = {'price': price.id, 'quantity': 1}
    if team:
        lo, hi = TEAM_SEATS[plan_key]
        qty = max(lo, min(hi, int(seats or lo)))
        line = {'price': price.id, 'quantity': qty,
                'adjustable_quantity': {'enabled': True, 'minimum': lo, 'maximum': hi}}
        meta['seats'] = str(qty)
        if team_name:
            meta['team_name'] = team_name[:60]
    session = stripe.checkout.Session.create(
        mode='subscription',
        **who,
        line_items=[line],
        metadata=meta,
        subscription_data={'metadata': meta},
        client_reference_id=str(user_id),
        # instant activation v1: the page confirms this session on return, without waiting for the webhook
        success_url=f'{FRONTEND_URL}/plans?success=1&plan={plan_key}&cs={{CHECKOUT_SESSION_ID}}',
        cancel_url=f'{FRONTEND_URL}/plans?cancelled=1',
        allow_promotion_codes=True,
        billing_address_collection='auto',
        locale='auto',
    )
    return session.url


_portal = {'id': None}


def _portal_config() -> str:
    """Billing portal configuration of plans v4: cancel at period end, card, invoices and switching
    between the personal plans (monthly or yearly) with proration."""
    if _portal['id']:
        return _portal['id']
    _init_stripe()
    for c in stripe.billing_portal.Configuration.list(limit=20, active=True).data:
        if (c.get('metadata') or {}).get('deiza') == 'plans-v4':
            _portal['id'] = c.id
            return c.id
    by_key = _prices()['by_key']
    products = {}
    for plan in PERSONAL_PLANS:
        for kind in ('monthly', 'yearly'):
            pr = by_key.get(f'deiza_{plan}_{kind}')
            if pr:
                products.setdefault(pr.product, []).append(pr.id)
    c = stripe.billing_portal.Configuration.create(
        business_profile={'headline': 'Deiza — tu suscripción',
                          'privacy_policy_url': f'{FRONTEND_URL}/legal/privacidad',
                          'terms_of_service_url': f'{FRONTEND_URL}/legal/terminos'},
        default_return_url=f'{FRONTEND_URL}/plans',
        features={
            'customer_update': {'enabled': True, 'allowed_updates': ['email', 'address', 'tax_id']},
            'invoice_history': {'enabled': True},
            'payment_method_update': {'enabled': True},
            'subscription_cancel': {'enabled': True, 'mode': 'at_period_end',
                                    'cancellation_reason': {'enabled': True, 'options': [
                                        'too_expensive', 'missing_features', 'switched_service',
                                        'unused', 'low_quality', 'other']}},
            'subscription_update': {'enabled': True, 'default_allowed_updates': ['price'],
                                    'proration_behavior': 'always_invoice',
                                    'products': [{'product': k, 'prices': v} for k, v in products.items()]},
        },
        metadata={'deiza': 'plans-v4'},
    )
    _portal['id'] = c.id
    return c.id


def create_portal_session(customer_id: str, change_to: str = None, subscription_id: str = None) -> str:
    """Stripe billing portal: cancel, change card, invoices. With `change_to` (a price id) and the
    subscription, it opens straight on the confirmation of that plan change (prorated)."""
    _init_stripe()
    args = dict(customer=customer_id, return_url=f'{FRONTEND_URL}/plans', configuration=_portal_config())
    if change_to and subscription_id:
        sub = stripe.Subscription.retrieve(subscription_id)
        item = sub['items']['data'][0]
        args['flow_data'] = {
            'type': 'subscription_update_confirm',
            'subscription_update_confirm': {'subscription': subscription_id,
                                            'items': [{'id': item['id'], 'price': change_to, 'quantity': 1}]},
            'after_completion': {'type': 'redirect',
                                 'redirect': {'return_url': f'{FRONTEND_URL}/plans?success=1'}},
        }
    return stripe.billing_portal.Session.create(**args).url


def cancel_at_period_end(subscription_id: str):
    _init_stripe()
    try:
        stripe.Subscription.modify(subscription_id, cancel_at_period_end=True)
    except Exception as e:
        logger.warning('Could not schedule the end of %s: %s', subscription_id, e)


def create_gift_checkout_session(buyer_email: str, plan_key: str, buyer_user_id: int) -> str:
    """One-time payment for 30 days of a personal plan; on success a gift code is emailed."""
    _init_stripe()
    if plan_key not in GIFT_PLANS:
        raise ValueError(f'No gift for plan: {plan_key}')
    price = price_for(plan_key, 'gift')
    session = stripe.checkout.Session.create(
        mode='payment',
        customer_email=buyer_email,
        line_items=[{'price': price.id, 'quantity': 1}],
        metadata={
            'user_id': str(buyer_user_id),
            'plan_key': plan_key,
            'duration_days': str(PLAN_DURATION_DAYS),
            'is_gift': 'true',
        },
        success_url=f'{FRONTEND_URL}/plans?gift_success=1&plan={plan_key}&sid={{CHECKOUT_SESSION_ID}}',
        cancel_url=f'{FRONTEND_URL}/plans?cancelled=1',
    )
    return session.url


def handle_webhook(payload: bytes, sig_header: str) -> dict:
    _init_stripe()
    webhook_secret = os.environ.get('STRIPE_WEBHOOK_SECRET', '')
    return stripe.Webhook.construct_event(payload, sig_header, webhook_secret)


def retrieve_checkout_session(session_id: str):
    _init_stripe()
    return stripe.checkout.Session.retrieve(session_id)


def retrieve_subscription(sub_id: str):
    _init_stripe()
    return stripe.Subscription.retrieve(sub_id)


def subscription_period_end(sub) -> int:
    """current_period_end lives on the subscription in older API versions and on its items in newer ones."""
    end = sub.get('current_period_end')
    if not end:
        items = (sub.get('items') or {}).get('data') or []
        end = max((it.get('current_period_end') or 0 for it in items), default=0)
    return int(end or 0)


def subscription_plan(sub):
    """(plan_key, seats) from a subscription's first item."""
    items = (sub.get('items') or {}).get('data') or []
    if not items:
        return (sub.get('metadata') or {}).get('plan_key'), 1
    it = items[0]
    plan, _ = plan_for_price((it.get('price') or {}).get('id', ''))
    return plan or (sub.get('metadata') or {}).get('plan_key'), int(it.get('quantity') or 1)
