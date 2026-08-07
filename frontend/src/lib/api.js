import axios from "axios";

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;

const http = axios.create({ baseURL: API, withCredentials: true });

export function errMsg(detail, fallback = "Something went wrong.") {
  if (detail == null) return fallback;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail))
    return detail.map((e) => (e && typeof e.msg === "string" ? e.msg : JSON.stringify(e))).join(" ");
  if (typeof detail === "object") return detail.message || detail.msg || JSON.stringify(detail);
  return String(detail);
}

export const api = {
  me: () => http.get("/auth/me"),
  login: (payload) => http.post("/auth/login", payload),
  register: (payload) => http.post("/auth/register", payload),
  logout: () => http.post("/auth/logout"),
  mfaSetup: () => http.post("/auth/mfa/setup"),
  mfaEnable: (code) => http.post("/auth/mfa/enable", { code }),
  mfaDisable: (code) => http.post("/auth/mfa/disable", { code }),

  products: () => http.get("/market/products"),
  ticker: (s) => http.get(`/market/ticker/${s}`),
  orderbook: (s) => http.get(`/market/orderbook/${s}?depth=14`),
  trades: (s) => http.get(`/market/trades/${s}?limit=30`),
  candles: (s, res) => http.get(`/market/candles/${s}?resolution=${res}&count=250`),

  placeOrder: (payload) => http.post("/trading/orders", payload),
  orders: (status) => http.get(`/trading/orders${status ? `?status=${status}` : ""}`),
  cancelOrder: (id) => http.delete(`/trading/orders/${id}`),
  modifyOrder: (id, payload) => http.patch(`/trading/orders/${id}`, payload),
  cancelAll: (symbol) => http.post(`/trading/orders/cancel-all${symbol ? `?symbol=${symbol}` : ""}`),
  reversePosition: (symbol) => http.post(`/trading/positions/${symbol}/reverse`),
  closePosition: (symbol, fraction) => http.post(`/trading/positions/${symbol}/close?fraction=${fraction}`),
  positions: () => http.get("/trading/positions"),
  account: () => http.get("/trading/account"),
  risk: () => http.get("/trading/risk"),
  updateRisk: (payload) => http.put("/trading/risk", payload),
  killSwitch: () => http.post("/trading/kill-switch"),
  calc: (payload) => http.post("/trading/calc", payload),
  brokers: () => http.get("/trading/brokers"),

  keys: () => http.get("/vault/keys"),
  addKey: (payload) => http.post("/vault/keys", payload),
  testKey: (id) => http.post(`/vault/keys/${id}/test`),
  healthCheckKeys: () => http.post("/vault/keys/health-check"),
  rotateKey: (id, payload) => http.post(`/vault/keys/${id}/rotate`, payload),
  revokeKey: (id) => http.delete(`/vault/keys/${id}`),
  audit: () => http.get("/vault/audit"),

  uploadMedia: (formData) => http.post("/media/upload", formData, { headers: { "Content-Type": "multipart/form-data" } }),
  media: () => http.get("/media"),
  deleteMedia: (id) => http.delete(`/media/${id}`),
  journalList: () => http.get("/journal"),
  journalCreate: (payload) => http.post("/journal", payload),
  journalDelete: (id) => http.delete(`/journal/${id}`),
};

export const mediaUrl = (id) => `${API}/media/files/${id}`;

export default http;
