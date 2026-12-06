"use client";

import { useState } from "react";
import { toast } from "sonner";
import {
  useCreateAdminUserMutation,
  useGetAdminUsersQuery,
  useGetDlqEntriesQuery,
  useGetOutboxEventsQuery,
  useGetTenantSettingsQuery,
  useReplayDlqEntryMutation,
  useReplayOutboxEventMutation,
  useUpdateAdminUserMutation,
  useUpdateTenantSettingsMutation,
} from "@/store/catalogApi";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { PageHeader } from "@/components/ui/page-header";

export default function AdminPage() {
  const { data: users = [] } = useGetAdminUsersQuery();
  const { data: settings } = useGetTenantSettingsQuery();
  const { data: dlq = [] } = useGetDlqEntriesQuery();
  const { data: outbox } = useGetOutboxEventsQuery();
  const [createUser] = useCreateAdminUserMutation();
  const [updateUser] = useUpdateAdminUserMutation();
  const [updateSettings] = useUpdateTenantSettingsMutation();
  const [replayDlq] = useReplayDlqEntryMutation();
  const [replayOutbox] = useReplayOutboxEventMutation();

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState("supplier_operator");
  const [budget, setBudget] = useState("");
  const [retention, setRetention] = useState("");

  async function handleCreateUser(e: React.FormEvent) {
    e.preventDefault();
    try {
      await createUser({ email, password, role }).unwrap();
      toast.success("User created");
      setEmail("");
      setPassword("");
    } catch (err: any) {
      toast.error(err?.data?.detail || "Failed to create user");
    }
  }

  async function handleSaveSettings(e: React.FormEvent) {
    e.preventDefault();
    try {
      await updateSettings({
        ai_monthly_budget_usd: budget ? Number(budget) : undefined,
        source_retention_days: retention ? Number(retention) : undefined,
      }).unwrap();
      toast.success("Tenant settings saved");
    } catch (err: any) {
      toast.error(err?.data?.detail || "Failed to save settings");
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Tenant Administration"
        description="Manage team roles, AI cost guardrails, retention policies, and dead-letter queue replay."
      />

      <div className="grid gap-6 md:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Tenant Cost & Retention Guardrails</CardTitle>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleSaveSettings} className="space-y-3">
              <div className="text-xs text-muted-foreground">
                Current budget: {settings?.ai_monthly_budget_usd ?? "Unlimited"} USD | Retention:{" "}
                {settings?.source_retention_days ?? 90} days
              </div>
              <Input
                type="number"
                step="0.01"
                placeholder="Monthly AI Budget (USD)"
                value={budget}
                onChange={(e) => setBudget(e.target.value)}
              />
              <Input
                type="number"
                placeholder="Source File Retention (Days)"
                value={retention}
                onChange={(e) => setRetention(e.target.value)}
              />
              <Button type="submit" size="sm">Save Guardrails</Button>
            </form>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">Add Team Member</CardTitle>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleCreateUser} className="space-y-3">
              <Input
                type="email"
                placeholder="user@company.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
              />
              <Input
                type="password"
                placeholder="Initial password (min 8 chars)"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
              <select
                className="w-full rounded-md border bg-background px-3 py-2 text-sm"
                value={role}
                onChange={(e) => setRole(e.target.value)}
              >
                <option value="supplier_operator">supplier_operator</option>
                <option value="catalogue_manager">catalogue_manager</option>
                <option value="reviewer">reviewer</option>
                <option value="analyst">analyst</option>
                <option value="integration_service">integration_service</option>
                <option value="tenant_admin">tenant_admin</option>
              </select>
              <Button type="submit" size="sm">Create User</Button>
            </form>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Team Members ({users.length})</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          {users.map((u) => (
            <div key={u.id} className="flex items-center justify-between border rounded-md p-2.5 text-sm">
              <div className="flex items-center gap-2">
                <span className="font-medium">{u.email}</span>
                <Badge variant="outline">{u.role}</Badge>
                {!u.is_active && <Badge variant="destructive">Disabled</Badge>}
              </div>
              <Button
                variant="outline"
                size="sm"
                onClick={() => updateUser({ id: u.id, is_active: !u.is_active })}
              >
                {u.is_active ? "Disable" : "Enable"}
              </Button>
            </div>
          ))}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Dead-Letter Queue ({dlq.length})</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          {dlq.length === 0 ? (
            <p className="text-sm text-muted-foreground">No failed jobs in dead-letter streams.</p>
          ) : (
            dlq.map((entry) => (
              <div key={`${entry.dlq_key}:${entry.msg_id}`} className="flex items-center justify-between border rounded-md p-2.5 text-sm">
                <div className="space-y-0.5">
                  <div className="font-mono text-xs">{entry.dlq_key} • {entry.aggregate_id}</div>
                  <div className="text-xs text-muted-foreground">{entry.error_class}: {entry.error}</div>
                </div>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={async () => {
                    await replayDlq({ dlq_key: entry.dlq_key, msg_id: entry.msg_id });
                    toast.success("Replayed DLQ entry");
                  }}
                >
                  Replay
                </Button>
              </div>
            ))
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">
            Transactional Outbox ({outbox?.counts?.PENDING ?? 0} pending, {outbox?.counts?.FAILED ?? 0} failed)
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          {!outbox || outbox.events.length === 0 ? (
            <p className="text-sm text-muted-foreground">No outbox events recorded.</p>
          ) : (
            outbox.events.map((ev) => (
              <div key={ev.id} className="flex items-center justify-between border rounded-md p-2.5 text-sm">
                <div className="space-y-0.5">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-xs">{ev.aggregate_type} • {ev.aggregate_id}</span>
                    <Badge variant={ev.status === "FAILED" ? "destructive" : ev.status === "PENDING" ? "warning" : "secondary"}>
                      {ev.status}
                    </Badge>
                  </div>
                  {ev.last_error && (
                    <div className="text-xs text-muted-foreground">{ev.last_error}</div>
                  )}
                </div>
                {(ev.status === "FAILED" || ev.status === "PENDING") && (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={async () => {
                      await replayOutbox(ev.id);
                      toast.success("Outbox event queued for replay");
                    }}
                  >
                    Replay
                  </Button>
                )}
              </div>
            ))
          )}
        </CardContent>
      </Card>
    </div>
  );
}
