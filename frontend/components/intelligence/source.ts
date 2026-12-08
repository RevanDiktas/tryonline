import {
  intelligenceApi,
  type IntelligenceAction, type IntelligenceActionStatus, type IntelligenceActionsResponse,
  type IntelligenceDecisionBody, type IntelligenceModelRun, type IntelligenceProduct, type IntelligenceReadiness,
  type IntelligenceSegment, type IntelligenceSegmentsResponse, type IntelligenceSizeCurve, type IntelligenceSummary,
} from '@/lib/api';

/** Everything the Intelligence screens read or write, so they run against the API or the dev fixture. */
export interface IntelligenceSource {
  getActions(status: IntelligenceActionStatus | 'all'): Promise<IntelligenceActionsResponse>;
  decide(id: string, body: IntelligenceDecisionBody): Promise<IntelligenceAction>;
  listProducts(): Promise<IntelligenceProduct[]>;
  getSizeCurve(productId: string): Promise<IntelligenceSizeCurve>;
  getSegments(): Promise<IntelligenceSegment[]>;
  getReadiness(): Promise<IntelligenceReadiness[]>;
  getModels(): Promise<IntelligenceModelRun[]>;
}

export function apiSource(shop: string): IntelligenceSource {
  return {
    getActions: (status) => intelligenceApi.getActions(status, shop),
    decide: (id, body) => intelligenceApi.decideAction(id, body, shop),
    listProducts: async () => (await intelligenceApi.getProducts(shop)).products ?? [],
    getSizeCurve: (productId) => intelligenceApi.getSizeCurve(productId, shop),
    getSegments: async () => (await intelligenceApi.getSegments(shop)).segments ?? [],
    getReadiness: async () => (await intelligenceApi.getReadiness(shop)).signals ?? [],
    getModels: async () => (await intelligenceApi.getModels(shop)).runs ?? [],
  };
}

// ---------------------------------------------------------------- dev-only mock
// Used only when NODE_ENV !== 'production' and NEXT_PUBLIC_INTELLIGENCE_MOCK=1. The fixtures are the
// real routes' responses for a synthetic brand (engine + TestClient), regenerated, never hand-written.
// URL switches: ?mock=empty (low-data store), ?mock=error (load fails), ?mock_fail=1 (decisions fail).

type Fixture = {
  actions_all: IntelligenceActionsResponse;
  products: { products: IntelligenceProduct[] };
  size_curves: Record<string, IntelligenceSizeCurve>;
  segments: IntelligenceSegmentsResponse;
  models: { runs: IntelligenceModelRun[] };
  readiness: { signals: IntelligenceReadiness[] };
};

export const MOCK_ENABLED =
  process.env.NODE_ENV !== 'production' && process.env.NEXT_PUBLIC_INTELLIGENCE_MOCK === '1';

const DAY = 86_400_000;
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Mirror of store.summarise (3b.8), so a mock decision moves the strip the way the API would. */
function summarise(actions: IntelligenceAction[]): IntelligenceSummary {
  const since = Date.now() - 30 * DAY;
  const open = actions.filter((a) => a.status === 'proposed');
  const recent = actions.filter((a) => a.decided_at && Date.parse(a.decided_at) >= since);
  const acted = recent.filter((a) => a.status === 'accepted' || a.status === 'executed').length;
  const dismissed = recent.filter((a) => a.status === 'dismissed').length;
  let realised = 0;
  for (const a of actions) for (const o of a.outcomes ?? []) {
    if (Date.parse(o.measured_at) >= since && o.realised_eur != null) realised += o.realised_eur;
  }
  return {
    open: open.length,
    impact_eur_open: Math.round(open.reduce((s, a) => s + (a.impact_eur ?? 0), 0) * 100) / 100,
    accepted_30d: acted, acted_on_30d: acted, dismissed_30d: dismissed, total_30d: recent.length,
    accept_rate: acted + dismissed ? acted / (acted + dismissed) : null,
    realised_eur_30d: Math.round(realised * 100) / 100,
  };
}

export async function mockSource(): Promise<IntelligenceSource> {
  const q = new URLSearchParams(window.location.search);
  const scenario = q.get('mock') || 'full';
  const failDecisions = q.get('mock_fail') === '1';
  const raw = scenario === 'empty'
    ? (await import('./__fixtures__/empty.json')).default
    : (await import('./__fixtures__/full.json')).default;
  const fx = JSON.parse(JSON.stringify(raw)) as Fixture;
  const actions = fx.actions_all.actions;
  const loadFails = scenario === 'error';

  const guard = async <T,>(v: () => T, ms = 350): Promise<T> => {
    await wait(ms);
    if (loadFails) throw new Error('Mock: the intelligence service is unavailable');
    return v();
  };

  return {
    getActions: (status) => guard(() => ({
      actions: actions
        .filter((a) => status === 'all' || a.status === status)
        .sort((a, b) => (b.priority ?? 0) - (a.priority ?? 0)),
      summary: summarise(actions),
    })),
    // Mirror of BaseStore._decide_row.
    async decide(id, body) {
      await wait(700);
      if (failDecisions) throw new Error('Mock: the decision could not be saved');
      const a = actions.find((x) => x.id === id);
      if (!a) throw new Error('Action not found');
      const now = new Date().toISOString();
      if (body.decision === 'snooze') {
        a.status = 'snoozed';
        a.payload = { ...a.payload, snoozed_until: new Date(Date.now() + (body.snooze_days ?? 7) * DAY).toISOString() };
      } else if (body.decision === 'execute') {
        if (!a.executable) throw new Error("This action can't be done automatically; accept it to mark it done");
        a.status = 'executed'; a.decided_at = now;
      } else {
        a.status = body.decision === 'accept' ? 'accepted' : 'dismissed';
        a.decided_at = now;
      }
      return JSON.parse(JSON.stringify(a)) as IntelligenceAction;
    },
    listProducts: () => guard(() => fx.products.products),
    getSizeCurve: (productId) => guard(() => {
      const c = fx.size_curves[productId];
      if (!c) throw new Error('No data for this product');
      return c;
    }),
    getSegments: () => guard(() => fx.segments.segments),
    getReadiness: () => guard(() => fx.readiness.signals),
    getModels: () => guard(() => fx.models.runs),
  };
}
