import { mockApi } from "@/lib/mock/adapter";
import type { ActivityEvent } from "@/lib/types/domain";
import { httpApi } from "./http";
import type { VerificationApi } from "./types";

const newestFirst = (a: ActivityEvent, b: ActivityEvent) => (a.at < b.at ? 1 : a.at > b.at ? -1 : 0);

/**
 * Live mode: real reports and sources come from FastAPI; the labelled demo
 * workspace (fixtures in `lib/mock`) is layered on top when Settings › Data
 * includes demo content, so the landing preview and demo reports keep working
 * on the deployed site. The mock returns nothing when `includeDemo` is off.
 * Demo IDs never collide with backend IDs, so detail lookups try the demo
 * fixtures first and fall through to the backend.
 */
const liveWithDemo: VerificationApi = {
  ...httpApi,

  async getDashboard(scope) {
    const [live, demo] = await Promise.all([httpApi.getDashboard(scope), mockApi.getDashboard(scope)]);
    return {
      completedReports: [...live.completedReports, ...demo.completedReports],
      recentReports: [...live.recentReports, ...demo.recentReports],
      claims: [...live.claims, ...demo.claims],
      activity: [...live.activity, ...demo.activity].sort(newestFirst),
    };
  },
  async getReports(scope) {
    const [live, demo] = await Promise.all([httpApi.getReports(scope), mockApi.getReports(scope)]);
    return [...live, ...demo];
  },
  async getReport(id, scope) {
    return (await mockApi.getReport(id, scope)) ?? httpApi.getReport(id, scope);
  },
  async getClaims(id, scope) {
    return (await mockApi.getReport(id, scope)) ? mockApi.getClaims(id, scope) : httpApi.getClaims(id, scope);
  },
  async getClaim(id, index, scope) {
    return (await mockApi.getReport(id, scope)) ? mockApi.getClaim(id, index, scope) : httpApi.getClaim(id, index, scope);
  },
  async getCitations(id, scope) {
    return (await mockApi.getReport(id, scope)) ? mockApi.getCitations(id, scope) : httpApi.getCitations(id, scope);
  },
  async getSources(scope) {
    const [live, demo] = await Promise.all([httpApi.getSources(scope), mockApi.getSources(scope)]);
    return { items: [...live.items, ...demo.items], coverage: live.coverage ?? demo.coverage };
  },
  async getSource(id, scope) {
    return (await mockApi.getSource(id, scope)) ?? httpApi.getSource(id, scope);
  },
  async getActivity(scope) {
    const [live, demo] = await Promise.all([httpApi.getActivity(scope), mockApi.getActivity(scope)]);
    return [...live, ...demo].sort(newestFirst);
  },
  async getSearchIndex(scope) {
    const [live, demo] = await Promise.all([httpApi.getSearchIndex(scope), mockApi.getSearchIndex(scope)]);
    return [...live, ...demo];
  },
};

/**
 * The only entry point components use for data. Set NEXT_PUBLIC_API_MODE=http
 * (and NEXT_PUBLIC_API_BASE_URL) to use FastAPI, with demo content layered on top.
 */
export const api: VerificationApi = process.env.NEXT_PUBLIC_API_MODE === "http" ? liveWithDemo : mockApi;

export const {
  getDashboard,
  getReports,
  getReport,
  getClaims,
  getClaim,
  getCitations,
  getSources,
  getSource,
  getActivity,
  getSearchIndex,
  uploadDocument,
  startVerification,
  getVerification,
  cancelVerification,
} = api;

/** Alias matching the job-polling name used in the implementation brief. */
export const getVerificationProgress = getVerification;

export type { ScopeOptions, SourceDetail, UploadResult, VerificationApi } from "./types";
