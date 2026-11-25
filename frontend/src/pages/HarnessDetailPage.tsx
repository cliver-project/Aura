import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  Download,
  ExternalLink,
  Package,
  Pencil,
  Play,
  ShieldCheck,
} from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router-dom";
import { toast } from "sonner";

import { api } from "@/api/client";
import type {
  ExportBundle,
  HarnessDetail,
  HarnessEvalRun,
  HarnessValidation,
} from "@/api/types";
import {
  formatHarnessDate,
  HarnessEvalCard,
  HarnessPanel,
  HarnessStepList,
  HarnessValidationCard,
  jsonText,
} from "@/components/harness/HarnessBits";
import { HarnessMcpTab } from "@/components/harness/HarnessMcpTab";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs } from "@/components/ui/tabs";

const EXPORT_TIMEOUT_MS = 300_000;

function targetSummary(detail: HarnessDetail): string {
  const platform = detail.target?.platform?.trim() ?? "";
  const marketplaces = (detail.target?.marketplaces ?? []).filter(Boolean);
  return [platform, marketplaces.join(", ")].filter(Boolean).join(" · ");
}

/**
 * Mirrors the mcp.json entry the exporter writes for bundled stdio servers,
 * so the detail page shows the runtime contract the agent client registers.
 */
function runtimeMcpConfig(detail: HarnessDetail): string {
  const servers: Record<string, unknown> = {};
  for (const server of detail.local_servers) {
    servers[server.name] = {
      type: "stdio",
      command: "python3",
      args: [`${server.directory}/${server.entrypoint}`],
      env: {},
    };
  }
  for (const name of detail.mcp_servers) {
    servers[name] = { type: "<from your MCP client configuration>" };
  }
  return jsonText({ mcpServers: servers });
}

export function HarnessDetailPage() {
  const { name = "" } = useParams();
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [tab, setTab] = useState("overview");

  const detailQuery = useQuery({
    queryKey: ["harness", name],
    queryFn: async () => (await api.get<HarnessDetail>(`/harnesses/${name}`)).data,
  });
  const historyQuery = useQuery({
    queryKey: ["exports"],
    queryFn: async () => (await api.get<ExportBundle[]>("/exports")).data,
  });
  const validate = useMutation({
    mutationFn: async () =>
      (
        await api.post<HarnessValidation>(`/harnesses/${name}/validate`, undefined, {
          timeout: EXPORT_TIMEOUT_MS,
        })
      ).data,
    onSuccess: (result) => {
      if (result.valid) toast.success(t("harness.validation.passed"));
      else toast.error(t("harness.validation.failed"));
      void queryClient.invalidateQueries({ queryKey: ["harness", name] });
      void queryClient.invalidateQueries({ queryKey: ["harnesses"] });
    },
    onError: (error: Error) =>
      toast.error(t("harness.validation.failed"), { description: error.message }),
  });
  const exportHarness = useMutation({
    mutationFn: async () =>
      (
        await api.post<ExportBundle>(
          "/exports",
          { recipe: name },
          { timeout: EXPORT_TIMEOUT_MS },
        )
      ).data,
    onSuccess: () => toast.success(t("exports.succeeded")),
    onError: (error: Error) =>
      toast.error(t("exports.failed"), { description: error.message }),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ["exports"] });
      void queryClient.invalidateQueries({ queryKey: ["harness", name] });
    },
  });
  const runEvals = useMutation({
    mutationFn: async () =>
      (
        await api.post<HarnessEvalRun>(`/harnesses/${name}/evals`, undefined, {
          timeout: EXPORT_TIMEOUT_MS,
        })
      ).data,
    onSuccess: (result) => {
      if (result.status === "passed") {
        toast.success(t("harness.evalsPassed", { count: result.passed }));
      } else {
        toast.error(t("harness.evalsFailed"), {
          description: result.error ?? undefined,
        });
      }
      void queryClient.invalidateQueries({ queryKey: ["harness", name] });
      void queryClient.invalidateQueries({ queryKey: ["harnesses"] });
    },
    onError: (error: Error) =>
      toast.error(t("harness.evalsFailed"), { description: error.message }),
  });

  if (detailQuery.isLoading) {
    return <Skeleton className="h-[36rem] w-full" />;
  }
  if (detailQuery.isError) {
    return (
      <Card>
        <CardContent className="space-y-1 py-10 text-center">
          <p className="text-sm font-medium">{t("errors.loadFailed")}</p>
          <p className="text-xs text-muted-foreground">{detailQuery.error.message}</p>
          <Button variant="outline" onClick={() => detailQuery.refetch()}>
            {t("harness.retry")}
          </Button>
        </CardContent>
      </Card>
    );
  }
  const detail = detailQuery.data;
  if (!detail) return null;
  const history = (historyQuery.data ?? []).filter((bundle) => bundle.name === name);
  const record = validate.data ?? detail.builder?.last_validation ?? null;
  const output = validate.data?.output;
  const evalRun = runEvals.data ?? detail.builder?.last_eval_run ?? null;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-2">
          <Button variant="ghost" size="sm" asChild className="-ml-2">
            <Link to="/harness">
              <ArrowLeft className="size-4" />
              {t("harness.back")}
            </Link>
          </Button>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-2xl font-semibold tracking-tight">{detail.name}</h2>
            {detail.version ? <Badge variant="muted">v{detail.version}</Badge> : null}
            <Badge variant={detail.source === "private" ? "info" : "secondary"}>
              {detail.source === "private"
                ? t("exports.sourcePrivate")
                : t("exports.sourceBuiltin")}
            </Badge>
            <Badge variant={detail.valid ? "success" : "destructive"}>
              {detail.valid ? t("exports.valid") : t("exports.invalid")}
            </Badge>
          </div>
          <p className="max-w-3xl text-sm text-muted-foreground">
            {detail.description || t("common.noData")}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {detail.repo_url ? (
            <Button variant="outline" asChild>
              <a href={detail.repo_url} target="_blank" rel="noreferrer">
                <ExternalLink className="size-4" />
                {t("harness.openRepo")}
              </a>
            </Button>
          ) : null}
          {detail.editable ? (
            <Button variant="outline" asChild>
              <Link to={`/harness/${detail.name}/edit`}>
                <Pencil className="size-4" />
                {t("harness.edit")}
              </Link>
            </Button>
          ) : null}
          <Button
            variant="outline"
            disabled={runEvals.isPending}
            onClick={() => runEvals.mutate()}
          >
            <Play className="size-4" />
            {runEvals.isPending ? t("harness.runningEvals") : t("harness.runEvals")}
          </Button>
          <Button
            variant="outline"
            disabled={validate.isPending}
            onClick={() => validate.mutate()}
          >
            <ShieldCheck className="size-4" />
            {validate.isPending ? t("harness.validation.running") : t("harness.validate")}
          </Button>
          <Button
            disabled={!detail.valid || exportHarness.isPending}
            onClick={() => exportHarness.mutate()}
          >
            <Package className="size-4" />
            {exportHarness.isPending ? t("exports.exporting") : t("exports.export")}
          </Button>
        </div>
      </div>

      <Tabs
        value={tab}
        onChange={setTab}
        tabs={[
          { value: "overview", label: t("harness.tabs.overview") },
          { value: "skill", label: t("harness.tabs.skill") },
          { value: "contracts", label: t("harness.tabs.contracts") },
          { value: "mcp", label: t("harness.tabs.mcp") },
          { value: "server", label: t("harness.tabs.server") },
          { value: "evals", label: t("harness.tabs.evals") },
          { value: "history", label: t("harness.tabs.history") },
        ]}
      />

      {tab === "overview" ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">{t("harness.overview")}</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3 text-sm">
              <p>
                <span className="text-muted-foreground">{t("exports.target")}: </span>
                {targetSummary(detail) || t("common.none")}
              </p>
              <p>
                <span className="text-muted-foreground">{t("exports.mcp")}: </span>
                {[...detail.mcp_servers, ...detail.local_mcp_servers].join(", ") ||
                  t("common.none")}
              </p>
              <p>
                <span className="text-muted-foreground">{t("exports.knowledge")}: </span>
                {detail.knowledge.join(", ") || t("common.none")}
              </p>
              <p>
                <span className="text-muted-foreground">{t("harness.builder.template")}: </span>
                {detail.builder?.template || t("common.none")}
              </p>
              <p className="break-all">
                <span className="text-muted-foreground">{t("harness.repository")}: </span>
                {detail.repo_url ? (
                  <a
                    className="text-primary underline-offset-2 hover:underline"
                    href={detail.repo_url}
                    target="_blank"
                    rel="noreferrer"
                  >
                    {detail.repo_url}
                  </a>
                ) : (
                  t("harness.noRepository")
                )}
              </p>
              <p>
                <span className="text-muted-foreground">{t("harness.builder.updatedAt")}: </span>
                {formatHarnessDate(detail.builder?.updated_at) || t("common.none")}
              </p>
              {detail.error ? <p className="text-destructive">{detail.error}</p> : null}
            </CardContent>
          </Card>
          {detail.editable ? (
            <Card>
              <CardHeader>
                <CardTitle className="text-base">{t("harness.progress")}</CardTitle>
                <CardDescription>{t("harness.progressHint")}</CardDescription>
              </CardHeader>
              <CardContent>
                <HarnessStepList steps={detail.steps} />
              </CardContent>
            </Card>
          ) : (
            <Card>
              <CardHeader>
                <CardTitle className="text-base">{t("harness.progress")}</CardTitle>
                <CardDescription>{t("harness.builtinHint")}</CardDescription>
              </CardHeader>
            </Card>
          )}
          {record ? (
            <div className="lg:col-span-2">
              <HarnessValidationCard record={record} output={output} />
            </div>
          ) : null}
          {evalRun ? (
            <div className="lg:col-span-2">
              <HarnessEvalCard record={evalRun} />
            </div>
          ) : null}
          <Card className="lg:col-span-2">
            <CardHeader>
              <CardTitle className="text-base">{t("harness.files")}</CardTitle>
              <CardDescription>{t("harness.filesHint", { count: detail.files.length })}</CardDescription>
            </CardHeader>
            <CardContent>
              <ul className="grid gap-1 text-xs text-muted-foreground sm:grid-cols-2">
                {detail.files.map((file) => (
                  <li key={file.path} className="truncate font-mono">
                    {file.path}
                  </li>
                ))}
              </ul>
            </CardContent>
          </Card>
        </div>
      ) : null}

      {tab === "skill" ? (
        <HarnessPanel title={t("harness.skill")} value={detail.skill_md || t("common.noData")} />
      ) : null}

      {tab === "contracts" ? (
        <div className="space-y-6">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">{t("harness.runtimeContract")}</CardTitle>
              <CardDescription>{t("harness.runtimeHint")}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3 text-sm text-muted-foreground">
              <p>{t("harness.runtimeFlow")}</p>
              <HarnessPanel title={t("harness.mcpConfig")} value={runtimeMcpConfig(detail)} />
              <p>{t("harness.workBuddyHint")}</p>
            </CardContent>
          </Card>
          <HarnessPanel
            title={t("harness.inputContract")}
            value={detail.input_schema ? jsonText(detail.input_schema) : t("common.noData")}
          />
          <HarnessPanel
            title={t("harness.outputContract")}
            value={detail.result_schema ? jsonText(detail.result_schema) : t("common.noData")}
          />
          <HarnessPanel
            title={t("harness.pipeline")}
            value={detail.pipeline ? jsonText(detail.pipeline) : t("common.noData")}
          />
        </div>
      ) : null}

      {tab === "mcp" ? <HarnessMcpTab harnessName={detail.name} /> : null}

      {tab === "server" ? (
        <div className="space-y-4">
          {detail.local_servers.length === 0 ? (
            <Card>
              <CardContent className="py-10 text-center text-sm text-muted-foreground">
                {t("harness.noServers")}
              </CardContent>
            </Card>
          ) : (
            detail.local_servers.map((server) => (
              <Card key={server.name}>
                <CardHeader>
                  <CardTitle className="text-base">{server.name}</CardTitle>
                  <CardDescription className="font-mono">
                    {server.directory}/{server.entrypoint}
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-4">
                  <HarnessPanel title={t("harness.serverSource")} value={server.source || t("common.noData")} />
                  <HarnessPanel
                    title={t("harness.serverRequirements")}
                    value={server.requirements || t("common.noData")}
                  />
                  {server.readme ? (
                    <HarnessPanel title={t("harness.serverReadme")} value={server.readme} />
                  ) : null}
                </CardContent>
              </Card>
            ))
          )}
        </div>
      ) : null}

      {tab === "evals" ? (
        <div className="space-y-4">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="space-y-1">
                  <CardTitle className="text-base">{t("harness.evals")}</CardTitle>
                  <CardDescription>{t("harness.evalsHint")}</CardDescription>
                </div>
                <Button
                  variant="outline"
                  disabled={runEvals.isPending}
                  onClick={() => runEvals.mutate()}
                >
                  <Play className="size-4" />
                  {runEvals.isPending ? t("harness.runningEvals") : t("harness.runEvals")}
                </Button>
              </div>
            </CardHeader>
          </Card>
          {evalRun ? (
            <HarnessEvalCard record={evalRun} />
          ) : (
            <Card>
              <CardContent className="py-6 text-center text-sm text-muted-foreground">
                {t("harness.evalNoRun")}
              </CardContent>
            </Card>
          )}
          {detail.evals.map((testCase) => (
            <Card key={testCase.name}>
              <CardHeader>
                <CardTitle className="text-base">{testCase.name}</CardTitle>
                {testCase.error ? (
                  <CardDescription className="text-destructive">{testCase.error}</CardDescription>
                ) : null}
              </CardHeader>
              <CardContent className="grid gap-4 lg:grid-cols-2">
                <HarnessPanel title={t("harness.evalInput")} value={jsonText(testCase.input)} />
                <HarnessPanel title={t("harness.evalExpected")} value={jsonText(testCase.expected)} />
              </CardContent>
            </Card>
          ))}
        </div>
      ) : null}

      {tab === "history" ? (
        <div className="space-y-2">
          {history.length === 0 ? (
            <Card>
              <CardContent className="py-12 text-center text-sm text-muted-foreground">
                {t("exports.emptyHistory")}
              </CardContent>
            </Card>
          ) : (
            history.map((bundle) => (
              <Card key={bundle.id}>
                <CardContent className="flex flex-wrap items-center gap-3 p-4">
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">v{bundle.version}</span>
                      <Badge variant={bundle.status === "succeeded" ? "success" : "destructive"}>
                        {t(`status.${bundle.status}`, { defaultValue: bundle.status })}
                      </Badge>
                    </div>
                    <p className="text-xs text-muted-foreground">
                      {t("exports.createdAt")}: {formatHarnessDate(bundle.created_at)}
                      {bundle.sha256
                        ? ` · ${t("exports.checksum")}: ${bundle.sha256.slice(0, 12)}`
                        : ""}
                    </p>
                    {bundle.error ? (
                      <p className="text-xs text-destructive">{bundle.error}</p>
                    ) : null}
                  </div>
                  {bundle.download_url ? (
                    <Button variant="outline" size="sm" asChild>
                      <a href={bundle.download_url} download>
                        <Download className="size-3.5" />
                        {t("exports.download")}
                      </a>
                    </Button>
                  ) : null}
                </CardContent>
              </Card>
            ))
          )}
        </div>
      ) : null}
    </div>
  );
}
