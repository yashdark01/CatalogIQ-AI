import { BaseQueryFn, FetchArgs, FetchBaseQueryError, createApi, fetchBaseQuery } from "@reduxjs/toolkit/query/react";
import { unwrapApiEnvelope } from "@/lib/catalog-helpers";

export interface User {
  id: string;
  tenant_id: string;
  email: string;
  role: string;
}

export interface Supplier {
  id: string;
  tenant_id: string;
  external_code?: string | null;
  name: string;
  created_at: string;
}

export interface InspectSupplierItem {
  code: string;
  name: string;
  row_count: number;
  supplier_id?: string;
  supplier_name?: string;
}

export interface CatalogInspectResponse {
  import_id: string;
  status: string;
  total_rows: number;
  existing_suppliers: InspectSupplierItem[];
  missing_suppliers: InspectSupplierItem[];
}

export interface CatalogItem {
  id: string;
  import_job_id: string;
  supplier_id: string | null;
  supplier_name: string;
  supplier_code: string;
  supplier_sku: string | null;
  title: string;
  brand: string | null;
  price: string | number | null;
  currency: string | null;
  status: string;
  error_code: string | null;
  error_detail: string | null;
  created_at: string;
}

export interface ImportJob {
  id: string;
  tenant_id: string;
  supplier_id: string;
  created_by: string;
  status: string;
  filename: string;
  content_type: string;
  byte_size: number;
  checksum: string;
  idempotency_key: string;
  mapping_version: number | null;
  total_rows: number;
  processed_rows: number;
  valid_rows: number;
  review_rows: number;
  failed_rows: number;
  error_rows: number;
  started_at: string | null;
  completed_at: string | null;
  error_summary: string | null;
  created_at: string;
  updated_at: string;
}

export interface SupplierProductRow {
  id: string;
  import_job_id: string;
  source_record_key: string;
  supplier_sku: string | null;
  raw_data: Record<string, unknown>;
  normalized_data: Record<string, unknown> | null;
  status: "VALID" | "REVIEW" | "FAILED";
  error_code: string | null;
  error_detail: string | null;
  created_at: string;
}

export interface MappingProfile {
  id: string;
  tenant_id: string;
  supplier_id: string;
  version: number;
  fields: Record<string, string>;
  is_active: boolean;
  created_at: string;
}

export interface AiModelInfo {
  provider: string;
  model: string;
  label: string;
  configured: boolean;
  is_default: boolean;
}

export interface AiModelsResponse {
  default_provider: string;
  default_model: string;
  models: AiModelInfo[];
}

export interface CanonicalProduct {
  id: string;
  canonical_title: string;
  brand: string | null;
  model: string | null;
  category_path: string | null;
  attributes: Record<string, unknown>;
  quality_score: number;
  status: string;
  offer_count: number;
  offers: {
    id: string;
    supplier_id: string;
    supplier_sku: string | null;
    price: string | null;
    currency: string | null;
  }[];
  created_at: string;
}

export interface ReviewTask {
  id: string;
  status: string;
  priority: string;
  assigned_to: string | null;
  reason: string;
  decision: string | null;
  supplier_product_id: string;
  supplier_product_version: number;
  canonical_product_id: string | null;
  canonical_product: {
    id: string;
    canonical_title: string;
    brand: string | null;
    model: string | null;
    category_path: string | null;
  } | null;
  supplier_sku: string | null;
  raw_data: Record<string, unknown> | null;
  normalized_data: Record<string, unknown> | null;
  enrichment: Record<string, unknown> | null;
  model_name: string | null;
  match: {
    score: number;
    decision: string;
    evidence: string[];
    canonical_product_id: string | null;
  } | null;
  created_at: string;
}

export interface AuditEvent {
  id: string;
  actor_id: string | null;
  entity_type: string;
  entity_id: string;
  action: string;
  before_data: Record<string, unknown> | null;
  after_data: Record<string, unknown> | null;
  reason: string | null;
  created_at: string;
}

export interface ChannelListing {
  id: string;
  canonical_product_id: string;
  canonical_title: string;
  brand: string | null;
  channel: string;
  status: string;
  external_listing_id: string | null;
  error_message: string | null;
  published_at: string | null;
  updated_at: string;
}

export interface OutboxEventItem {
  id: string;
  aggregate_type: string;
  aggregate_id: string;
  stream_key: string;
  status: string;
  attempts: number;
  last_error: string | null;
  created_at: string;
}

export interface OutboxSummary {
  counts: Record<string, number>;
  oldest_pending_seconds: number;
  events: OutboxEventItem[];
}

export interface DashboardStats {
  suppliers: number;
  imports: number;
  pending_reviews: number;
  canonical_products: number;
  approved_products: number;
  published_listings: number;
}

const rawBaseQuery = fetchBaseQuery({
  baseUrl: "/api/v1",
  credentials: "include",
  responseHandler: async (response) => {
    if (response.status === 204) return null;
    const text = await response.text();
    if (!text) return null;
    try {
      return JSON.parse(text);
    } catch {
      return { detail: text };
    }
  },
});

const baseQuery: BaseQueryFn<string | FetchArgs, unknown, FetchBaseQueryError> = async (
  args,
  api,
  extraOptions
) => {
  const result = await rawBaseQuery(args, api, extraOptions);
  if (result.error) {
    return result;
  }
  const payload = result.data;
  if (payload && typeof payload === "object" && "data" in payload) {
    return { data: unwrapApiEnvelope(payload) };
  }
  return result;
};

export const catalogApi = createApi({
  reducerPath: "catalogApi",
  baseQuery,
  refetchOnFocus: true,
  refetchOnReconnect: true,
  tagTypes: ["Supplier", "ImportJob", "Me", "Product", "Review", "Listing", "Audit", "Admin"],
  endpoints: (builder) => ({
    getMe: builder.query<User, void>({
      query: () => "/auth/me",
      providesTags: ["Me"],
    }),
    login: builder.mutation<User, { email: string; password: string }>({
      query: (body) => ({
        url: "/auth/login",
        method: "POST",
        body,
      }),
      invalidatesTags: ["Me"],
    }),
    logout: builder.mutation<void, void>({
      query: () => ({ url: "/auth/logout", method: "POST" }),
      invalidatesTags: ["Me"],
      async onQueryStarted(_arg, { dispatch, queryFulfilled }) {
        try {
          await queryFulfilled;
        } finally {
          dispatch(catalogApi.util.resetApiState());
        }
      },
    }),
    getSuppliers: builder.query<Supplier[], void>({
      query: () => "/catalog/suppliers",
      providesTags: ["Supplier"],
    }),
    createSupplier: builder.mutation<Supplier, { name: string }>({
      query: (body) => ({
        url: "/catalog/suppliers",
        method: "POST",
        body,
      }),
      invalidatesTags: ["Supplier"],
    }),
    createImport: builder.mutation<ImportJob, { formData: FormData; idempotencyKey: string }>({
      query: ({ formData, idempotencyKey }) => ({
        url: "/catalog/imports",
        method: "POST",
        body: formData,
        headers: { "Idempotency-Key": idempotencyKey },
      }),
      invalidatesTags: ["ImportJob"],
    }),
    getImports: builder.query<ImportJob[], void>({
      query: () => "/catalog/imports",
      providesTags: ["ImportJob"],
    }),
    getImport: builder.query<ImportJob, string>({
      query: (id) => `/catalog/imports/${id}`,
      providesTags: (_result, _err, id) => [{ type: "ImportJob", id }],
    }),
    retryImport: builder.mutation<ImportJob, string>({
      query: (id) => ({
        url: `/catalog/imports/${id}/retry`,
        method: "POST",
      }),
      invalidatesTags: (_result, _err, id) => [{ type: "ImportJob", id }, "ImportJob"],
    }),
    cancelImport: builder.mutation<ImportJob, string>({
      query: (id) => ({
        url: `/catalog/imports/${id}/cancel`,
        method: "POST",
      }),
      invalidatesTags: (_result, _err, id) => [{ type: "ImportJob", id }, "ImportJob"],
    }),
    updateImport: builder.mutation<ImportJob, { id: string; filename: string }>({
      query: ({ id, filename }) => ({
        url: `/catalog/imports/${id}`,
        method: "PATCH",
        body: { filename },
      }),
      invalidatesTags: (_result, _err, { id }) => [{ type: "ImportJob", id }, "ImportJob"],
    }),
    deleteImport: builder.mutation<{ deleted: boolean; id: string }, string>({
      query: (id) => ({
        url: `/catalog/imports/${id}`,
        method: "DELETE",
      }),
      invalidatesTags: ["ImportJob"],
    }),
    getImportRows: builder.query<
      SupplierProductRow[],
      { id: string; status?: string; limit?: number; offset?: number }
    >({
      query: ({ id, status, limit = 50, offset = 0 }) => {
        const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
        if (status) params.set("status", status);
        return `/catalog/imports/${id}/rows?${params.toString()}`;
      },
      providesTags: (_result, _err, { id }) => [{ type: "ImportJob", id }],
    }),
    getSupplierMappings: builder.query<MappingProfile[], string>({
      query: (supplierId) => `/catalog/suppliers/${supplierId}/mappings`,
      providesTags: ["Supplier"],
    }),
    createSupplierMapping: builder.mutation<
      MappingProfile,
      { supplierId: string; fields: Record<string, string> }
    >({
      query: ({ supplierId, fields }) => ({
        url: `/catalog/suppliers/${supplierId}/mappings`,
        method: "POST",
        body: { fields },
      }),
      invalidatesTags: ["Supplier"],
    }),
    getAiModels: builder.query<AiModelsResponse, void>({
      query: () => "/ai/models",
      keepUnusedDataFor: 0,
    }),
    enrichImport: builder.mutation<
      { import_id: string; provider: string; model: string; queued: boolean },
      { id: string; provider?: string; model?: string }
    >({
      query: ({ id, provider, model }) => ({
        url: `/catalog/imports/${id}/enrich`,
        method: "POST",
        body: { provider, model },
      }),
      invalidatesTags: (_result, _err, { id }) => [
        "Product",
        "Review",
        "ImportJob",
        { type: "ImportJob", id },
      ],
    }),
    getProducts: builder.query<CanonicalProduct[], void>({
      query: () => "/catalog/products",
      providesTags: ["Product"],
    }),
    getReviews: builder.query<ReviewTask[], string | void>({
      query: (status = "PENDING") => `/catalog/reviews?status=${status || "PENDING"}`,
      providesTags: ["Review"],
    }),
    assignReview: builder.mutation<{ id: string; assigned_to: string }, string>({
      query: (id) => ({
        url: `/catalog/reviews/${id}/assign`,
        method: "POST",
      }),
      invalidatesTags: ["Review", "Audit"],
    }),
    decideReview: builder.mutation<
      { id: string; status: string; decision: string; version: number },
      {
        id: string;
        decision: "APPROVED" | "REJECTED" | "EDIT_APPROVE" | "MERGE";
        note?: string;
        expected_version?: number;
        field_overrides?: Record<string, string>;
        target_canonical_id?: string;
      }
    >({
      query: ({ id, ...body }) => ({
        url: `/catalog/reviews/${id}/decide`,
        method: "POST",
        body,
      }),
      invalidatesTags: ["Review", "Product", "Audit"],
    }),
    getAuditEvents: builder.query<AuditEvent[], void>({
      query: () => "/catalog/audit",
      providesTags: ["Audit"],
    }),
    approveProduct: builder.mutation<{ id: string; status: string }, string>({
      query: (id) => ({
        url: `/catalog/products/${id}/approve`,
        method: "POST",
      }),
      invalidatesTags: ["Product", "Audit"],
    }),
    publishProduct: builder.mutation<
      { listing_id: string; channel: string; status: string },
      { id: string; channel: string }
    >({
      query: ({ id, channel }) => ({
        url: `/catalog/products/${id}/publish`,
        method: "POST",
        body: { channel },
      }),
      invalidatesTags: ["Listing", "Product", "Audit"],
    }),
    getListings: builder.query<ChannelListing[], void>({
      query: () => "/catalog/listings",
      providesTags: ["Listing"],
    }),
    reconcileListing: builder.mutation<
      { id: string; status: string; remote: Record<string, unknown> },
      string
    >({
      query: (id) => ({
        url: `/catalog/listings/${id}/reconcile`,
        method: "POST",
      }),
      invalidatesTags: ["Listing", "Audit"],
    }),
    getDashboard: builder.query<DashboardStats, void>({
      query: () => "/catalog/dashboard",
      providesTags: ["Supplier", "ImportJob", "Product", "Review", "Listing"],
    }),
    inspectCatalog: builder.mutation<CatalogInspectResponse, FormData>({
      query: (formData) => ({
        url: "/catalog/inspect",
        method: "POST",
        body: formData,
      }),
      invalidatesTags: ["ImportJob"],
    }),
    confirmCatalogImport: builder.mutation<
      { import_id: string; status: string; created_suppliers: number; skipped_suppliers: number },
      { id: string; decisions: { code: string; name: string; action: "CREATE" | "SKIP" }[] }
    >({
      query: ({ id, decisions }) => ({
        url: `/catalog/imports/${id}/confirm`,
        method: "POST",
        body: { decisions },
      }),
      invalidatesTags: ["Supplier", "ImportJob"],
    }),
    getCatalogItems: builder.query<
      CatalogItem[],
      { supplier_id?: string; status?: string; q?: string } | void
    >({
      query: (args) => {
        const params = new URLSearchParams();
        if (args?.supplier_id) params.set("supplier_id", args.supplier_id);
        if (args?.status) params.set("status", args.status);
        if (args?.q) params.set("q", args.q);
        const qs = params.toString();
        return `/catalog/catalog-items${qs ? `?${qs}` : ""}`;
      },
      providesTags: ["ImportJob"],
    }),
    suggestMappings: builder.mutation<any, FormData>({
      query: (formData) => ({
        url: "/mappings/suggest",
        method: "POST",
        body: formData,
      }),
    }),
    updateMappingRun: builder.mutation<any, { id: string; mappings: any[] }>({
      query: ({ id, mappings }) => ({
        url: `/mappings/${id}`,
        method: "PATCH",
        body: { mappings },
      }),
    }),
    approveMappingRun: builder.mutation<
      any,
      { id: string; save_profile: boolean; profile_name: string }
    >({
      query: ({ id, ...body }) => ({
        url: `/mappings/${id}/approve`,
        method: "POST",
        body,
      }),
      invalidatesTags: ["Supplier", "Audit"],
    }),
    getAdminUsers: builder.query<
      { id: string; email: string; role: string; is_active: boolean; supplier_ids: string[]; created_at: string }[],
      void
    >({
      query: () => "/admin/users",
      providesTags: ["Admin"],
    }),
    createAdminUser: builder.mutation<
      any,
      { email: string; password: string; role: string; supplier_ids?: string[] }
    >({
      query: (body) => ({ url: "/admin/users", method: "POST", body }),
      invalidatesTags: ["Admin"],
    }),
    updateAdminUser: builder.mutation<
      any,
      { id: string; role?: string; is_active?: boolean; revoke_sessions?: boolean }
    >({
      query: ({ id, ...body }) => ({ url: `/admin/users/${id}`, method: "PATCH", body }),
      invalidatesTags: ["Admin"],
    }),
    getTenantSettings: builder.query<
      { id: string; name: string; slug: string | null; ai_monthly_budget_usd: number | null; source_retention_days: number },
      void
    >({
      query: () => "/admin/tenant/settings",
      providesTags: ["Admin"],
    }),
    updateTenantSettings: builder.mutation<
      any,
      { slug?: string; ai_monthly_budget_usd?: number; source_retention_days?: number }
    >({
      query: (body) => ({ url: "/admin/tenant/settings", method: "PATCH", body }),
      invalidatesTags: ["Admin"],
    }),
    getDlqEntries: builder.query<
      { dlq_key: string; msg_id: string; aggregate_id: string; error_class: string; error: string; attempt: string; failed_at: string }[],
      void
    >({
      query: () => "/admin/dlq",
      providesTags: ["Admin"],
    }),
    replayDlqEntry: builder.mutation<any, { dlq_key: string; msg_id: string }>({
      query: (body) => ({ url: "/admin/dlq/replay", method: "POST", body }),
      invalidatesTags: ["Admin", "ImportJob"],
    }),
    getOutboxEvents: builder.query<OutboxSummary, string | void>({
      query: (status) => (status ? `/admin/outbox?status=${encodeURIComponent(status)}` : "/admin/outbox"),
      providesTags: ["Admin"],
    }),
    replayOutboxEvent: builder.mutation<{ replayed: boolean; id: string; status: string }, string>({
      query: (eventId) => ({ url: `/admin/outbox/${eventId}/replay`, method: "POST" }),
      invalidatesTags: ["Admin", "ImportJob"],
    }),
  }),
});

export const {
  useGetMeQuery,
  useLoginMutation,
  useLogoutMutation,
  useGetSuppliersQuery,
  useCreateSupplierMutation,
  useCreateImportMutation,
  useGetImportsQuery,
  useGetImportQuery,
  useRetryImportMutation,
  useCancelImportMutation,
  useUpdateImportMutation,
  useDeleteImportMutation,
  useGetImportRowsQuery,
  useGetSupplierMappingsQuery,
  useCreateSupplierMappingMutation,
  useGetAiModelsQuery,
  useEnrichImportMutation,
  useGetProductsQuery,
  useGetReviewsQuery,
  useAssignReviewMutation,
  useDecideReviewMutation,
  useGetAuditEventsQuery,
  useApproveProductMutation,
  usePublishProductMutation,
  useGetListingsQuery,
  useReconcileListingMutation,
  useGetDashboardQuery,
  useInspectCatalogMutation,
  useConfirmCatalogImportMutation,
  useGetCatalogItemsQuery,
  useSuggestMappingsMutation,
  useUpdateMappingRunMutation,
  useApproveMappingRunMutation,
  useGetAdminUsersQuery,
  useCreateAdminUserMutation,
  useUpdateAdminUserMutation,
  useGetTenantSettingsQuery,
  useUpdateTenantSettingsMutation,
  useGetDlqEntriesQuery,
  useReplayDlqEntryMutation,
  useGetOutboxEventsQuery,
  useReplayOutboxEventMutation,
} = catalogApi;
