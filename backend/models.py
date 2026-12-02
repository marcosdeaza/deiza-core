from datetime import datetime, timedelta
from database import db
import json

# Plan definitions — single source of truth
#
# Model availability per plan:
#   free   → fast (full) + pro (very limited, high multiplier)
#   friend → fast (full) + pro (limited) + ultra (limited, high multiplier) + design
#   signet → fast + pro + ultra + design (all generous limits)
#
# "design" = Deiza Design studio (image generation/editing with presets).
# Only paid plans get it.
#
# The "models" list controls which models are allowed at the API level.
# Fine-grained limits are handled via per-model token limits below.

# usage v2 — honest metering (30-sep-2026).
# Every request is measured in usage units (UU): input-token equivalents of what it really costs.
#   fresh input 1.0 · input the provider served from its cache 0.1 · context re-read on engines
#   that do not cache 0.25 · output and reasoning 5.0
# Then a per-model multiplier (Gas is cheap, Solid is the most expensive engine). Before this,
# chat charged only the visible answer (len/4: system prompt, history, files and reasoning were
# free, hence the "a whole conversation moves the bar 2 %") while Code charged every re-sent
# context in full.
UNIT_WEIGHTS = {'input': 1.0, 'cached': 0.1, 'reread': 0.25, 'output': 5.0}


def usage_units(prompt=0, completion=0, cached=0, reread=0, reasoning=0) -> int:
    """UU for one model call. `prompt` includes `cached` and `reread` (as providers report it);
    `reasoning` is only for providers that report thoughts apart from `completion`."""
    prompt, cached, reread = max(0, int(prompt or 0)), max(0, int(cached or 0)), max(0, int(reread or 0))
    cached = min(cached, prompt)
    reread = min(reread, prompt - cached)
    fresh = prompt - cached - reread
    out = max(0, int(completion or 0)) + max(0, int(reasoning or 0))
    w = UNIT_WEIGHTS
    return int(round(fresh * w['input'] + cached * w['cached'] + reread * w['reread'] + out * w['output']))


# Plans. Limits are UU per 5-hour window (the window starts with the first message, like a rolling window)
# plus a weekly cap of `weekly_windows` full windows.
# Calibration (medido en producción, sep-2026): a Liquid chat turn with history ~15-25k UU; a
# medium Code task (30 agent rounds) ~0.4M UU with Liquid and ~0.6M with Solid (it caches).
# Friend covers a long afternoon of coding (or ~150 chat turns) per window; Signet 2x that.
# plans v4 (20-nov-2026): Free (two modes), Friend, Signet, Ultra and the team plans Team and Company
# (limits per person). Free has two buckets: 'gratis' (Liquid 5.1 only, much more usage) and the
# trial of the full models (the old free limits). Paid limits only grow from plans v3.
def _paid(name, price, window, week, design, projects, files, extra=None):
    d = {
        'name': name, 'price_eur': price,
        'token_limit': window, 'weekly_limit': week, 'weekly_windows': max(1, round(week / window)),
        'models': ['fast', 'pro', 'ultra', 'design', 'code'], 'reset_hours': 5,
        'projects': projects, 'project_files': files,
        'model_token_limits': {'design': design},
    }
    d.update(extra or {})
    return d


PLANS = {
    'free': {
        'name': 'Free',
        'price_eur': 0,
        'token_limit': 300000,
        'weekly_windows': 5,
        'weekly_limit': 2500000,
        'models': ['fast', 'pro', 'ultra', 'code'],
        'reset_hours': 5,
        'projects': 1,
        'project_files': 5,
        'model_token_limits': {},
        # Free mode: one model (Liquid 5.1), no selector, five times the window of the trial
        'gratis': {'token_limit': 1500000, 'weekly_limit': 12000000, 'model': 'Liquid 5.1'},
    },
    # Free trial (plans v4.1): one week per account, no card. What Free used to be: Gas 5.5, Liquid 6,
    # a few images and Deiza Code, with the old Free limits. When it ends the account goes back to Free.
    'prueba': {
        'name': 'Prueba', 'price_eur': 0, 'trial_days': 7,
        'token_limit': 300000, 'weekly_windows': 5, 'weekly_limit': 2500000,
        'models': ['fast', 'pro', 'ultra', 'code'], 'reset_hours': 5,
        'projects': 3, 'project_files': 10, 'model_token_limits': {},
    },
    'friend':  _paid('Friend', 4.95, 4000000, 35000000, 800000, 10, 30),
    'signet':  _paid('Signet', 15, 12000000, 140000000, 2400000, 50, 100),
    'ultra':   _paid('Ultra', 60, 60000000, 700000000, 12000000, 200, 300, {'priority': True}),
    'team':    _paid('Team', 20, 12000000, 140000000, 2400000, 50, 100, {'per_seat': True, 'seats': [2, 50]}),
    'company': _paid('Company', 40, 30000000, 350000000, 6000000, 200, 300,
                     {'per_seat': True, 'seats': [3, 200], 'priority': True}),
}

# Per-model multiplier on top of the UU (relative cost of each engine). Free pays more for the
# big models so the free window is mostly Gas.
MODEL_TOKEN_MULTIPLIER = {
    'fast':   {'free': 0.5, 'friend': 0.35, 'signet': 0.35},
    'pro':    {'free': 2,   'friend': 1,    'signet': 1},
    'ultra':  {'free': 4,   'friend': 2,    'signet': 1.8},
    # Solid 5.5 (7-nov-2026): costs more than Liquid 5.5 ('pro', 1) and less than Solid 5 ('ultra', 2 / 1.8),
    # so the same quota lasts about a third longer than on Solid 5. Free has no access to Solid anyway.
    'ultra55': {'free': 3,  'friend': 1.5,  'signet': 1.35},
    # Liquid 6 (13-nov-2026): a quarter cheaper per unit than Liquid 5.5 ('pro', 1). Its engine spends ~1.2x the
    # units of Liquid 5.5 per message (it reasons before writing), so a message ends up ~8 % cheaper in quota.
    'pro6':    {'free': 1.5, 'friend': 0.75, 'signet': 0.75},
    # Plasma 1.0 (2-dic-2026): its engine costs about a third of Liquid 6's per token but writes more,
    # so a message lands near Liquid 6. Same multiplier as Liquid 6.
    'plasma':  {'free': 1.5, 'friend': 0.75, 'signet': 0.75},
    'design': {'free': 1,   'friend': 1,    'signet': 1},
    'image':  {'free': 1,   'friend': 1,    'signet': 1},
    'code':   {'free': 2,   'friend': 1,    'signet': 1},
    'vainilla': {'free': 0, 'friend': 0,    'signet': 0},
    'gratis':  {'free': 1},
}
for _m in MODEL_TOKEN_MULTIPLIER.values():
    if 'free' in _m:
        _m.setdefault('prueba', _m['free'])
    if 'signet' in _m:
        for _p in ('ultra', 'team', 'company'):
            _m.setdefault(_p, _m['signet'])

IMAGE_RAW_COST = 40000     # UU per generated/edited image
VIDEO_CLIP_COST = 300000   # UU per generated video clip

# Kept for older imports; the cap is per plan now (`weekly_windows`).
WEEKLY_WINDOWS = 8
WEEK = timedelta(days=7)

# weekly reset v1 (4-oct-2026): the week is a fixed 7-day period, like a rolling window's weekly limit. It
# starts on the hour the account was created and repeats every 7 days, so every user always knows
# when the weekly cap resets (whole, not little by little). Accounts without a date use this epoch.
WEEK_EPOCH = datetime(2026, 1, 5)

# Courtesy margin ("cortesía"): when the window or the week runs out while the user is working,
# the work in progress is not cut. Up to GRACE_FRACTION of the window more is served, and the
# model is told to wrap up: reach a stable point, save or deploy if that was the task, and leave
# a clean handoff (DEIZA_HANDOFF.md in Code, a Markdown handoff in chat) for the next session.
GRACE_FRACTION = 0.12
GRACE_ACTIVE_MINUTES = 15   # "working" = something was charged in the last N minutes
WARNING_PCT = 85


def billing_model(model, variant=None, upstream=None):
    """Usage key for a model call. Solid 5.5 is billed under its own multiplier ('ultra55'); Solid 5
    (variant 'solid5') and every other tier keep theirs. `upstream` is the engine for Code/API calls."""
    if variant == 'free51':
        return 'gratis'   # plans v4: Free mode has its own bucket
    if variant == 'plasma':
        return 'plasma'   # plasma 1.0 v1
    if upstream is not None:
        from plasma_launch import plasma_model
        if upstream == plasma_model():
            return 'plasma'
    if model in ('ultra', 'solid') and variant != 'solid5':
        import os
        from solid55_launch import solid55_enabled
        # solid 5.5 k3.1 v1: Solid 5.5 runs on K3.1 since 9-nov-2026
        solid55_upstream = os.getenv('SOLID55_MODEL', '').strip() or ''
        if solid55_enabled() and (upstream is None or upstream == solid55_upstream):
            return 'ultra55'
    if model in ('pro', 'liquid') and upstream is None:
        from liquid6_launch import liquid_generation
        if liquid_generation(model, variant) == '6':
            return 'pro6'
    if upstream is not None:
        # liquid 6 code v1: Code and the API on the Liquid 6 engine
        from liquid6_launch import liquid6_enabled, liquid6_model
        if upstream == liquid6_model() and liquid6_enabled() and model not in ('ultra', 'solid'):
            return 'pro6'
    return model


def get_multiplier(model: str, plan: str) -> float:
    """Get token multiplier for a model on a given plan."""
    return MODEL_TOKEN_MULTIPLIER.get(model, {}).get(plan, 1)


def weekly_limit_for(plan_key: str) -> int:
    # plans v3: explicit weekly caps (Free 2.5M, Friend 35M, Signet 85M); windows x N as a fallback
    info = PLANS.get(plan_key, PLANS['free'])
    if info.get('weekly_limit'):
        return int(info['weekly_limit'])
    return int(info['token_limit'] * info.get('weekly_windows', WEEKLY_WINDOWS))


def prune_usage_windows(max_hours: int = 192):
    """Delete usage records older than `max_hours` (rolling windows only ever
    need the most recent `reset_hours`, so anything older is junk)."""
    try:
        cutoff = datetime.utcnow() - timedelta(hours=max_hours)
        n = UsageWindow.query.filter(UsageWindow.created_at < cutoff).delete()
        if n:
            db.session.commit()
    except Exception:
        db.session.rollback()


class User(db.Model):
    """User model for authentication"""
    __tablename__ = 'users'
    
    id = db.Column(db.Integer, primary_key=True)
    google_id = db.Column(db.String(255), unique=True, nullable=True)  # nullable for magic-link users
    apple_id = db.Column(db.String(255), unique=True, nullable=True)   # Sign in with Apple (iOS app)
    email = db.Column(db.String(255), unique=True, nullable=False)
    name = db.Column(db.String(255))
    picture = db.Column(db.String(512))
    avatar_url = db.Column(db.String(500), nullable=True)

    def public_avatar_url(self):
        """avatar_url only when the uploaded file still exists (older builds kept avatars inside the
        container, so a redeploy left dangling URLs that showed a broken image on every device)."""
        url = self.avatar_url or None
        if not url or not url.startswith('/api/files/avatar/'):
            return url
        import os
        name = url.split('/api/files/avatar/', 1)[1].split('?', 1)[0]
        base = os.path.dirname(__file__)
        for folder in (os.path.join(base, 'instance', 'avatars'), os.path.join(base, 'uploads', 'avatars')):
            if os.path.isfile(os.path.join(folder, name)):
                return url
        return None
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_login = db.Column(db.DateTime, default=datetime.utcnow)
    
    # Relationships
    chats = db.relationship('Chat', backref='user', lazy=True, cascade='all, delete-orphan')
    plan = db.relationship('UserPlan', backref='user', uselist=False, cascade='all, delete-orphan')
    usage_windows = db.relationship('UsageWindow', backref='user', lazy=True, cascade='all, delete-orphan')
    memory = db.relationship('UserMemory', backref='user', uselist=False, cascade='all, delete-orphan')
    
    def __repr__(self):
        return f'<User {self.email}>'
    
    def get_plan(self) -> str:
        """Returns the user's current plan key (free/friend/signet). Auto-expires if past expires_at."""
        if self.plan:
            # Auto-expire one-time plans
            if self.plan.expires_at and self.plan.expires_at < datetime.utcnow():
                self.plan.plan_key = 'free'
                self.plan.expires_at = None
                try:
                    db.session.commit()
                except Exception:
                    db.session.rollback()
            return self.plan.plan_key
        return 'free'
    
    def get_active_usage_window(self) -> tuple:
        """
        Returns (window_start: Optional[datetime], windows: List[UsageWindow], next_reset: Optional[datetime]).

        Like a rolling window:
        - The usage credit window only starts when the user sends a message.
        - If the user has not sent any message within an active window, tokens_used is 0,
          no countdown timer runs, and 100% of the credit is available.
        - When a message is sent, a 5-hour (reset_hours) window begins at that message's created_at timestamp.
        - Once reset_hours pass since the start of that window, the window expires and usage resets to 0%
          until the user sends their next message.
        """
        now = datetime.utcnow()
        plan_key = self.get_plan()
        plan_info = PLANS.get(plan_key, PLANS['free'])
        reset_hours = plan_info.get('reset_hours', 5)
        period_delta = timedelta(hours=reset_hours)

        # Look for usage records in recent history (up to 48 hours)
        cutoff = now - timedelta(hours=max(48, reset_hours * 2))
        records = UsageWindow.query.filter(
            UsageWindow.user_id == self.id,
            UsageWindow.created_at >= cutoff
        ).order_by(UsageWindow.created_at.asc()).all()
        records = [r for r in records if self._in_bucket(r)]

        if not records:
            return None, [], None

        # Partition records into tumbling windows anchored to the first message of each window
        cur_start = None
        cur_records = []

        for r in records:
            if cur_start is None or r.created_at >= cur_start + period_delta:
                # Start of a new window
                cur_start = r.created_at
                cur_records = [r]
            else:
                cur_records.append(r)

        # Check if the latest window is still active
        if cur_start and now < cur_start + period_delta:
            next_reset = cur_start + period_delta
            return cur_start, cur_records, next_reset

        # All previous windows have expired
        return None, [], None

    # plans v4: Free users have two usage buckets. Set `user.usage_bucket = 'gratis'` before asking for
    # usage to read Free mode's; everything else (the trial of the full models, paid plans) excludes it.
    def _in_bucket(self, r) -> bool:
        if getattr(self, 'usage_bucket', None) == 'gratis':
            return r.model == 'gratis'
        return r.model != 'gratis'

    def _limits(self) -> dict:
        plan_key = self.get_plan()
        if plan_key == 'free' and getattr(self, 'usage_bucket', None) == 'gratis':
            g = PLANS['free']['gratis']
            return {'token_limit': g['token_limit'], 'weekly_limit': g['weekly_limit']}
        info = PLANS.get(plan_key, PLANS['free'])
        return {'token_limit': info['token_limit'], 'weekly_limit': weekly_limit_for(plan_key)}

    def get_weekly_period(self, now=None) -> tuple:
        """(start, end) of the current weekly period. Fixed 7-day periods anchored on the hour the
        account was created (weekly reset v1), so the reset moment is known in advance."""
        now = now or datetime.utcnow()
        anchor = (self.created_at or WEEK_EPOCH).replace(minute=0, second=0, microsecond=0)
        if anchor > now:
            anchor = anchor - WEEK * (((anchor - now) // WEEK) + 1)
        start = anchor + WEEK * ((now - anchor) // WEEK)
        return start, start + WEEK

    def get_weekly_usage(self) -> dict:
        """Weighted tokens in the current weekly period against the weekly cap, and when it resets."""
        now = datetime.utcnow()
        limit = self._limits()['weekly_limit']
        start, end = self.get_weekly_period(now)
        records = UsageWindow.query.filter(
            UsageWindow.user_id == self.id,
            UsageWindow.created_at >= start,
        ).all()
        records = [r for r in records if self._in_bucket(r)]
        used = sum(r.weighted_tokens for r in records)
        remaining = max(0, limit - used)
        pct = min(100.0, round((used / limit) * 100, 1)) if limit > 0 else 0
        return {
            'used': used,
            'limit': limit,
            'remaining': remaining,
            'pct': pct,
            'exhausted': used >= limit,
            'period_start': start,
            'reset_at': end,
        }

    def get_current_usage(self) -> dict:
        """Usage of the current window and week, plus the courtesy-margin state:
        state = ok | warning (>= WARNING_PCT) | grace (over the limit, finishing work in progress)
        | exhausted (over the limit and the courtesy margin spent or not working)."""
        u = self._base_usage()
        limit = max(1, int(u.get('token_limit') or 1))
        pct = min(100.0, round(100.0 * (u.get('tokens_used') or 0) / limit, 1))
        u['pct'] = pct
        grace_limit = int(limit * GRACE_FRACTION)
        grace_used = 0
        if u.get('weekly_exhausted'):
            grace_used = max(0, int(u.get('weekly_used', 0)) - int(u.get('weekly_limit', 0)))
        elif u.get('exhausted'):
            grace_used = max(0, int(self._window_used_raw) - limit)
        u['grace_limit'] = grace_limit
        u['grace_used'] = min(grace_used, grace_limit)
        u['grace_remaining'] = max(0, grace_limit - grace_used)
        if not u.get('exhausted'):
            u['state'] = 'warning' if max(pct, float(u.get('weekly_pct') or 0)) >= WARNING_PCT else 'ok'
        else:
            last = UsageWindow.query.filter(UsageWindow.user_id == self.id).order_by(UsageWindow.created_at.desc()).first()
            working = bool(last and last.created_at >= datetime.utcnow() - timedelta(minutes=GRACE_ACTIVE_MINUTES))
            u['state'] = 'grace' if (working and u['grace_remaining'] > 0) else 'exhausted'
        u['grace_active'] = u['state'] == 'grace'
        return u

    def usage_gate(self) -> tuple:
        """(allowed, usage). Allowed while under the limit, or in the courtesy margin."""
        u = self.get_current_usage()
        return u['state'] != 'exhausted', u

    def _base_usage(self) -> dict:
        """Returns the current usage stats for the user (starts only when user talks)."""
        self._window_used_raw = 0
        now = datetime.utcnow()
        token_limit = self._limits()['token_limit']

        window_start, windows, next_reset = self.get_active_usage_window()
        weekly = self.get_weekly_usage()
        weekly_fields = {
            'weekly_used': weekly['used'],
            'weekly_limit': weekly['limit'],
            'weekly_remaining': weekly.get('remaining', max(0, weekly['limit'] - weekly['used'])),
            'weekly_pct': weekly.get('pct', 0),
            'weekly_exhausted': weekly['exhausted'],
            'weekly_reset_at': weekly['reset_at'].isoformat() + 'Z' if weekly.get('reset_at') else None,
            'weekly_reset_in_seconds': max(0, int((weekly['reset_at'] - now).total_seconds())) if weekly.get('reset_at') else None,
            'weekly_period_start': weekly['period_start'].isoformat() + 'Z' if weekly.get('period_start') else None,
        }

        if weekly['exhausted'] and weekly['reset_at']:
            # Weekly cap reached: report it as the limit in force until it lifts
            reset_in_seconds = max(0, int((weekly['reset_at'] - now).total_seconds()))
            tokens_used = sum(w.weighted_tokens for w in windows) if window_start else 0
            return {
                'tokens_used': max(tokens_used, token_limit),
                'token_limit': token_limit,
                'tokens_remaining': 0,
                'next_reset': weekly['reset_at'].isoformat() + 'Z',
                'reset_in_seconds': reset_in_seconds,
                'exhausted': True,
                'active_window': True,
                'limit_scope': 'weekly',
                **weekly_fields,
            }

        if window_start and next_reset:
            tokens_used = sum(w.weighted_tokens for w in windows)
            self._window_used_raw = tokens_used
            reset_in_seconds = max(0, int((next_reset - now).total_seconds()))
            return {
                'tokens_used': tokens_used,
                'token_limit': token_limit,
                'tokens_remaining': max(0, token_limit - tokens_used),
                'next_reset': next_reset.isoformat() + 'Z',
                'reset_in_seconds': reset_in_seconds,
                'exhausted': tokens_used >= token_limit,
                'active_window': True,
                'limit_scope': 'window',
                **weekly_fields,
            }
        else:
            return {
                'tokens_used': 0,
                'token_limit': token_limit,
                'tokens_remaining': token_limit,
                'next_reset': None,
                'reset_in_seconds': None,
                'exhausted': False,
                'active_window': False,
                'limit_scope': 'window',
                **weekly_fields,
            }

    def can_use_model(self, model_key: str) -> bool:
        """Check if user's plan allows this model."""
        plan_key = self.get_plan()
        plan_info = PLANS.get(plan_key, PLANS['free'])
        return model_key in plan_info['models']

    def record_usage(self, tokens: int, model: str):
        """Record usage (UU, see usage_units) with the plan-aware model multiplier."""
        plan_key = self.get_plan()
        multiplier = get_multiplier(model, plan_key)
        weighted = int(round(tokens * multiplier))
        window = UsageWindow(user_id=self.id, raw_tokens=tokens, weighted_tokens=weighted, model=model)
        db.session.add(window)

    def can_use_model_with_sublimit(self, model_key: str) -> tuple:
        """
        Returns (can_use: bool, reason: str).
        Checks both plan model access AND per-model sub-limits within active window.
        """
        plan_key = self.get_plan()
        plan_info = PLANS.get(plan_key, PLANS['free'])

        # Check model is in plan
        if model_key not in plan_info['models']:
            return False, 'plan_required'

        # Check per-model sub-limit within the current active window
        model_limits = plan_info.get('model_token_limits', {})
        if model_key in model_limits:
            sub_limit = model_limits[model_key]
            window_start, windows, next_reset = self.get_active_usage_window()
            if window_start and windows:
                model_tokens_used = sum(w.weighted_tokens for w in windows if w.model == model_key)
                if model_tokens_used >= sub_limit:
                    return False, 'model_sublimit'

        return True, 'ok'


class UserPlan(db.Model):
    """User subscription plan"""
    __tablename__ = 'user_plans'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, unique=True)
    plan_key = db.Column(db.String(20), nullable=False, default='free')  # free/friend/signet
    stripe_customer_id = db.Column(db.String(255), nullable=True)
    stripe_subscription_id = db.Column(db.String(255), nullable=True)
    activated_at = db.Column(db.DateTime, default=datetime.utcnow)
    expires_at = db.Column(db.DateTime, nullable=True)  # None = lifetime/manual
    team_id = db.Column(db.Integer, nullable=True)       # plans v4: seat in a Team/Company plan
    trial_used_at = db.Column(db.DateTime, nullable=True)  # plans v4.1: the free week was already used

    def __repr__(self):
        return f'<UserPlan user={self.user_id} plan={self.plan_key}>'


class Team(db.Model):
    """plans v4: a Team or Company plan. The owner pays for `seats`; members join with the invite link
    and get the team's plan on their own account until the team's paid period ends."""
    __tablename__ = 'teams'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False, default='Mi equipo')
    owner_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    plan_key = db.Column(db.String(20), nullable=False, default='team')
    seats = db.Column(db.Integer, nullable=False, default=2)
    invite_code = db.Column(db.String(32), unique=True, nullable=False)
    stripe_customer_id = db.Column(db.String(255), nullable=True)
    stripe_subscription_id = db.Column(db.String(255), nullable=True, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    expires_at = db.Column(db.DateTime, nullable=True)

    def members(self):
        return UserPlan.query.filter_by(team_id=self.id).all()

    def to_dict(self, with_members=False):
        d = {'id': self.id, 'name': self.name, 'plan': self.plan_key, 'seats': self.seats,
             'owner_id': self.owner_id, 'invite_code': self.invite_code,
             'expires_at': self.expires_at.isoformat() + 'Z' if self.expires_at else None}
        if with_members:
            rows = []
            for up in self.members():
                u = User.query.get(up.user_id)
                if u:
                    rows.append({'id': u.id, 'name': u.name, 'email': u.email, 'owner': u.id == self.owner_id})
            d['members'] = rows
            d['used'] = len(rows)
        return d


class UsageWindow(db.Model):
    """Token usage records per message (used for rolling 4h window)"""
    __tablename__ = 'usage_windows'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    raw_tokens = db.Column(db.Integer, default=0)
    weighted_tokens = db.Column(db.Integer, default=0)  # raw * model_multiplier
    model = db.Column(db.String(20), default='fast')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def __repr__(self):
        return f'<UsageWindow user={self.user_id} tokens={self.weighted_tokens}>'


class UserMemory(db.Model):
    """Persistent cross-chat memory per user (server-side source of truth)."""
    __tablename__ = 'user_memory'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, unique=True)
    items = db.Column(db.Text, default='[]')   # JSON list of facts {id, text, ts}
    enabled = db.Column(db.Boolean, default=True, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def get_items(self) -> list:
        try:
            val = json.loads(self.items) if self.items else []
            return val if isinstance(val, list) else []
        except Exception:
            return []

    def set_items(self, value: list):
        self.items = json.dumps(value)

    def __repr__(self):
        return f'<UserMemory user={self.user_id} items={len(self.get_items())}>'

class UserSkills(db.Model):
    """Per-user Skills configuration: enabled built-ins + custom instruction packs."""
    __tablename__ = 'user_skills'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, unique=True)
    data = db.Column(db.Text, default='{}')   # {"enabled": [keys], "custom": [{id,name,description,instructions,enabled}]}
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def get_data(self) -> dict:
        try:
            val = json.loads(self.data) if self.data else {}
            return val if isinstance(val, dict) else {}
        except Exception:
            return {}

    def set_data(self, value: dict):
        self.data = json.dumps(value, ensure_ascii=False)


class UserConversation(db.Model):
    """Server copy of the Design studio / Search conversations (they used to live only
    in localStorage, where one base64 photo could blow the quota and wipe everything).
    `data` holds the page's own message/turn list; media are stored as /api/files URLs."""
    __tablename__ = 'user_conversations'
    __table_args__ = (db.UniqueConstraint('user_id', 'kind', 'client_id', name='uq_user_conv'),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    kind = db.Column(db.String(16), nullable=False)          # 'design' | 'search'
    client_id = db.Column(db.String(48), nullable=False)
    title = db.Column(db.String(200), default='')
    pinned = db.Column(db.Boolean, default=False, nullable=False)
    data = db.Column(db.Text, default='{}')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def get_data(self) -> dict:
        try:
            val = json.loads(self.data) if self.data else {}
            return val if isinstance(val, dict) else {}
        except Exception:
            return {}

    def set_data(self, value: dict):
        self.data = json.dumps(value, ensure_ascii=False)

    def to_dict(self) -> dict:
        return {
            'id': self.client_id,
            'title': self.title or '',
            'pinned': bool(self.pinned),
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'data': self.get_data(),
        }


class Chat(db.Model):
    """Chat/Conversation model"""
    __tablename__ = 'chats'
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    title = db.Column(db.String(255), nullable=False)
    project_id = db.Column(db.Integer, db.ForeignKey('projects.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    pinned = db.Column(db.Boolean, default=False, nullable=False)
    mode = db.Column(db.String(16), default='chat', nullable=False, server_default='chat')  # deiza work v1: 'chat' | 'work'
    
    # Relationships
    messages = db.relationship('Message', backref='chat', lazy=True, cascade='all, delete-orphan', order_by='Message.created_at')
    
    def __repr__(self):
        return f'<Chat {self.id}: {self.title}>'

class Message(db.Model):
    """Message model for chat messages"""
    __tablename__ = 'messages'
    
    id = db.Column(db.Integer, primary_key=True)
    chat_id = db.Column(db.Integer, db.ForeignKey('chats.id'), nullable=False)
    role = db.Column(db.String(20), nullable=False)  # 'user' or 'assistant'
    content = db.Column(db.Text, nullable=False)
    artifact_json = db.Column(db.Text)  # JSON string for artifact data
    attachments_json = db.Column(db.Text)  # JSON: list of {name, mime_type, is_image, raw_bytes}
    meta_json = db.Column(db.Text)  # JSON: {sources: [...], images: [...]} from web grounding
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    @property
    def artifact_data(self):
        """Get artifact data as dictionary"""
        if self.artifact_json:
            try:
                return json.loads(self.artifact_json)
            except:
                return None
        return None

    @artifact_data.setter
    def artifact_data(self, value):
        """Set artifact data from dictionary"""
        if value:
            self.artifact_json = json.dumps(value)
        else:
            self.artifact_json = None

    @property
    def attachments_data(self):
        if self.attachments_json:
            try:
                return json.loads(self.attachments_json)
            except:
                return None
        return None

    @attachments_data.setter
    def attachments_data(self, value):
        if value:
            self.attachments_json = json.dumps(value)
        else:
            self.attachments_json = None

    @property
    def meta_data(self):
        if self.meta_json:
            try:
                return json.loads(self.meta_json)
            except Exception:
                return None
        return None

    @meta_data.setter
    def meta_data(self, value):
        self.meta_json = json.dumps(value) if value else None

    def __repr__(self):
        return f'<Message {self.id} ({self.role})>'


class MagicToken(db.Model):
    """One-time magic login tokens"""
    __tablename__ = 'magic_tokens'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    token_hash = db.Column(db.String(64), unique=True, nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    used = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def __repr__(self):
        return f'<MagicToken user={self.user_id} used={self.used}>'


class GiftCode(db.Model):
    """Gift codes — pre-paid plan activations that can be redeemed by any user."""
    __tablename__ = 'gift_codes'

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(16), unique=True, nullable=False)  # e.g. DEIZA-XXXX-XXXX
    plan_key = db.Column(db.String(20), nullable=False)  # friend / signet
    status = db.Column(db.String(20), nullable=False, default='available')  # available / redeemed
    is_admin_issued = db.Column(db.Boolean, default=False, nullable=False)
    purchased_by_email = db.Column(db.String(255), nullable=True)
    redeemed_by_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    redeemed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    stripe_session_id = db.Column(db.String(255), nullable=True)

    def __repr__(self):
        return f'<GiftCode {self.code} plan={self.plan_key} status={self.status}>'


class SharedArtifact(db.Model):
    """Publicly shareable artifacts (deiza.org/s/XXXX)"""
    __tablename__ = 'shared_artifacts'

    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(12), unique=True, nullable=False, index=True)
    title = db.Column(db.String(255), nullable=False, default='Untitled')
    content = db.Column(db.Text, nullable=False)
    artifact_type = db.Column(db.String(20), nullable=False, default='html')  # html/md/code
    created_by_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    view_count = db.Column(db.Integer, default=0, nullable=False)

    def __repr__(self):
        return f'<SharedArtifact slug={self.slug} type={self.artifact_type}>'


class SharedConversation(db.Model):
    """Publicly shareable read-only conversation snapshots (deiza.org/c/XXXX)"""
    __tablename__ = 'shared_conversations'

    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(12), unique=True, nullable=False, index=True)
    title = db.Column(db.String(255), nullable=False, default='Conversación compartida')
    kind = db.Column(db.String(10), nullable=False, default='chat')  # chat | message | thread
    payload = db.Column(db.Text, nullable=False)  # JSON: {"messages": [...]}
    created_by_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    view_count = db.Column(db.Integer, default=0, nullable=False)

    def __repr__(self):
        return f'<SharedConversation slug={self.slug} kind={self.kind}>'


class Project(db.Model):
    """User project: a folder of files + custom instructions that chats can be linked to."""
    __tablename__ = 'projects'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    instructions = db.Column(db.Text, default='')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    files = db.relationship('ProjectFile', backref='project', lazy=True, cascade='all, delete-orphan')
    chats = db.relationship('Chat', backref='project', lazy=True)

    def to_dict(self, with_files=False):
        d = {
            'id': self.id,
            'name': self.name,
            'instructions': self.instructions or '',
            'created_at': self.created_at.isoformat(),
            'updated_at': self.updated_at.isoformat(),
            'file_count': len(self.files),
            'chat_count': len(self.chats),
        }
        if with_files:
            d['files'] = [f.to_dict() for f in self.files]
        return d


class ProjectFile(db.Model):
    """A file inside a project. Text content is the extracted text; images keep raw bytes."""
    __tablename__ = 'project_files'

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey('projects.id'), nullable=False)
    name = db.Column(db.String(255), nullable=False)
    mime_type = db.Column(db.String(100), default='')
    content = db.Column(db.Text, default='')          # extracted text
    raw_bytes = db.Column(db.Text, nullable=True)     # base64, images only
    is_image = db.Column(db.Boolean, default=False)
    pinned = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'mime_type': self.mime_type or '',
            'is_image': bool(self.is_image),
            'pinned': bool(self.pinned) if hasattr(self, 'pinned') else False,
            'size_chars': len(self.content or '') if not self.is_image else len(self.raw_bytes or ''),
            'created_at': self.created_at.isoformat(),
        }


class ApiKey(db.Model):
    """Long-lived API key (public API, Deiza Code CLI)."""
    __tablename__ = 'api_keys'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    name = db.Column(db.String(120), nullable=False, default='pragmathic')
    key_hash = db.Column(db.String(128), unique=True, nullable=False)  # sha256 of raw key
    key_prefix = db.Column(db.String(12), nullable=False)              # e.g. pm_abc123
    last_used_at = db.Column(db.DateTime, nullable=True)
    last_ip = db.Column(db.String(64), nullable=True)
    revoked = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    # api pro v1: shown as dz_Ab3x...wxyz, request counter, where it was made, optional expiry
    last4 = db.Column(db.String(8), nullable=True)
    use_count = db.Column(db.Integer, default=0, nullable=False)
    source = db.Column(db.String(20), default='web', nullable=True)
    expires_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship('User', backref='api_keys', lazy=True)

    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'key_prefix': self.key_prefix,
            'revoked': bool(self.revoked),
            'last_used_at': self.last_used_at.isoformat() if self.last_used_at else None,
            'last_ip': self.last_ip,
            'created_at': self.created_at.isoformat(),
            'last4': self.last4,
            'display': (self.key_prefix or '').rstrip('.').rstrip('…') + '…' + (self.last4 or ''),
            'use_count': int(self.use_count or 0),
            'source': self.source or ('cli' if (self.name or '').startswith('Deiza Code CLI') else 'web'),
            'expires_at': self.expires_at.isoformat() if self.expires_at else None,
            'expired': bool(self.expires_at and self.expires_at < datetime.utcnow()),
        }
