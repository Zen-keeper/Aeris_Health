/**
 * Typed, transport-agnostic analytics emitter.
 *
 * The default sink only dispatches an in-page CustomEvent: no cookie, network
 * request or third-party SDK is involved. A host application can replace the
 * sink (after obtaining consent) to forward the same validated payload.
 * Never add tokens, idempotency keys, user identifiers or free-form input here.
 */

export interface AnalyticsItem {
  item_id?: string;
  item_name: string;
  item_variant?: string;
  price?: number;
  quantity?: number;
}

export interface ViewItemParams {
  currency: string;
  value: number;
  items: AnalyticsItem[];
}

export interface SelectItemParams {
  currency: string;
  item_list_id: string;
  item_list_name: string;
  interaction_type: string;
  items: AnalyticsItem[];
}

export interface AddToCartParams {
  currency: string;
  value: number;
  items: AnalyticsItem[];
}

export interface AnalyticsEventMap {
  view_item: ViewItemParams;
  select_item: SelectItemParams;
  add_to_cart: AddToCartParams;
}

export type AnalyticsEventName = keyof AnalyticsEventMap;

export type AnalyticsEvent = {
  [K in AnalyticsEventName]: {
    event: K;
    timestamp: string;
    params: AnalyticsEventMap[K];
  };
}[AnalyticsEventName];

export type AnalyticsSink = (event: AnalyticsEvent) => void;

/** Exposed so tests and host apps can observe events without a network call. */
export const ANALYTICS_EVENT_TYPE = 'pdp:analytics';

let sink: AnalyticsSink = (event) => {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent<AnalyticsEvent>(ANALYTICS_EVENT_TYPE, { detail: event }));
  }
};

/** Replace the sink; returns a function that restores the previous one. */
export function setAnalyticsSink(next: AnalyticsSink): () => void {
  const previous = sink;
  sink = next;
  return () => {
    sink = previous;
  };
}

export function resetAnalyticsSink(): void {
  sink = (event) => {
    if (typeof window !== 'undefined') {
      window.dispatchEvent(
        new CustomEvent<AnalyticsEvent>(ANALYTICS_EVENT_TYPE, { detail: event }),
      );
    }
  };
}

export function trackEvent<K extends AnalyticsEventName>(
  name: K,
  params: AnalyticsEventMap[K],
): void {
  sink({ event: name, timestamp: new Date().toISOString(), params } as AnalyticsEvent);
}
