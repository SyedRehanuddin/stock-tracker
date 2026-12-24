/** Backend response contracts. Browser cookie transport is confined to browser-auth.ts. */
export type Availability = 'AVAILABLE' | 'UNAVAILABLE' | 'UNKNOWN';
export type DeliveryState = 'PENDING' | 'RETRY' | 'DELIVERED' | 'FAILED' | 'CANCELED' | 'TEST_ACCEPTED';
export type ErrorCode = 'INVALID_IDENTIFIER' | 'UNSUPPORTED_IDENTIFIER' | 'PRODUCT_NOT_FOUND' | 'TIMEOUT' | 'TEMPORARY_FAILURE' | 'INVALID_DATA' | 'IDENTITY_MISMATCH' | 'UNKNOWN_AVAILABILITY' | 'STALE_OBSERVATION';
export interface OfferContext { seller_id: string | null; delivery_region: string | null; condition: string | null }
export interface CatalogItem { namespace: 'mock'; product_id: string; display_name: string; context: OfferContext; simulated: true }
export interface AmazonItem { namespace: 'amazon-in'; product_id: string; display_name: string; context: OfferContext; simulated: false }
export type WatchlistProduct = CatalogItem | AmazonItem;
export interface AmazonEntry { input: string; country: 'in'; pin: string; label: string | null }
export interface EntryResponse { subscription_id: string; product: WatchlistProduct; label: string | null; created_at: string }
export interface WatchlistResponse { items: EntryResponse[]; capacity: number }
export interface SavedError { code: ErrorCode; message: string; retryable: boolean }
export interface SavedPrice { amount: string; currency: string; simulated: true }
export interface Observation {
  id: string; sequence: number | null; provider_id: 'mock-stock'; simulated: true;
  availability: Availability; check_started_at: string; check_completed_at: string;
  observed_at: string | null; error: SavedError | null; price: SavedPrice | null;
}
export interface HistoryResponse { items: Observation[]; next_cursor: string | null }
export interface LatestResponse { check: Observation | null }
export interface RestockEvent {
  id: string; product_id: string; event_type: 'RESTOCK'; triggering_observation_id: string;
  previous_observation_id: string; triggering_sequence: number; previous_sequence: number;
  simulated: true; created_at: string;
}
export interface EventsResponse { items: RestockEvent[]; next_cursor: string | null }
export interface NotificationItem {
  id: string; event_id: string; product_id: string; channel: 'INTERNAL';
  state: DeliveryState; created_at: string; eligible_now: boolean;
}
export interface NotificationsResponse { items: NotificationItem[] }
export interface SettingsResponse {
  paused: boolean; notifications_enabled: boolean; email_enabled: boolean; telegram_enabled: boolean;
  notification_mode: 'CHANGE_ONLY' | 'EVERY_CHECK'; default_check_interval_seconds: number;
  capabilities: {
    event_types: ['RESTOCK']; writable_notification_modes: ['CHANGE_ONLY'];
    every_check_supported: false; external_delivery_enabled: false;
    interval_min_seconds: number; interval_max_seconds: number; default_interval_scope: 'NEW_SUBSCRIPTIONS';
  };
}
export interface TrackingResponse { subscription_id: string; status: 'ACTIVE' | 'PAUSED'; paused: boolean; interval_seconds: number; next_check_at: string }
export interface AccountResponse { id: string; email: string; role: 'MEMBER' | 'ADMIN'; status: 'ACTIVE' | 'DISABLED'; created_at: string }
export interface SessionResponse { id: string; created_at: string; expires_at: string; revoked_at: string | null; current: boolean; status: 'ACTIVE' | 'EXPIRED' | 'REVOKED' }
export interface SessionPage { items: SessionResponse[]; next_cursor: string | null }
export interface AddEntry { namespace?: 'mock'; product_id: string; context?: OfferContext; label?: string | null }
export interface LabelUpdate { label: string | null }
export type TrackingPatch = { paused?: boolean; interval_seconds?: number };
export type SettingsPatch = Partial<{
  paused: boolean; notifications_enabled: boolean; email_enabled: boolean; telegram_enabled: boolean;
  notification_mode: 'CHANGE_ONLY'; default_check_interval_seconds: number;
}>;
export interface HealthResponse { status: 'ok'; app: 'StockTracker V2' }

/** Documentation/building blocks only: deliberately no callable protected client.
 * IDs here are subscription UUIDs, not external SIM product identifiers.
 * History/events use opaque cursors; notifications have limit but no cursor.
 */
export const protectedContracts = {
  watchlist: '/api/watchlist',
  entry: (id: string) => '/api/watchlist/' + encodeURIComponent(id),
  latest: (id: string) => '/api/watchlist/' + encodeURIComponent(id) + '/latest-check',
  history: (id: string) => '/api/watchlist/' + encodeURIComponent(id) + '/history',
  events: (id: string) => '/api/watchlist/' + encodeURIComponent(id) + '/events',
  tracking: (id: string) => '/api/watchlist/' + encodeURIComponent(id) + '/tracking',
  notifications: '/api/notifications', settings: '/api/settings',
  me: '/api/auth/me', sessions: '/api/auth/sessions',
} as const;
