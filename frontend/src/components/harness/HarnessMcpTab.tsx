import { useQuery } from "@tanstack/react-query";
import { Copy } from "lucide-react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";

import { api } from "@/api/client";
import type {
  HarnessMcpServer,
  HarnessMcpView,
} from "@/api/types";
import { jsonText } from "@/components/harness/HarnessBits";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";

function CopyBlock({
  title,
  value,
  hint,
}: {
  title: string;
  value: string;
  hint?: string;
}) {
  const { t } = useTranslation();

  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      toast.success(t("harness.mcp.copied"));
    } catch {
      toast.error(t("harness.mcp.copyFailed"));
    }
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <h4 className="text-sm font-medium">{title}</h4>
          {hint ? <p className="text-xs text-muted-foreground">{hint}</p> : null}
        </div>
        <Button variant="outline" size="sm" onClick={() => void copy()}>
          <Copy className="size-3.5" />
          {t("harness.mcp.copy")}
        </Button>
      </div>
      <pre className="max-h-[28rem] overflow-auto whitespace-pre-wrap break-words rounded-md border bg-muted/30 p-3 text-xs">
        {value}
      </pre>
    </div>
  );
}

function ServerCapabilities({ server }: { server: HarnessMcpServer }) {
  const { t } = useTranslation();
  return (
    <>
      <div className="space-y-3">
        <h3 className="text-sm font-semibold">
          {t("harness.mcp.tools")} ({server.tools.length})
        </h3>
        {server.tools.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("harness.mcp.noTools")}</p>
        ) : (
          server.tools.map((tool) => (
            <div key={tool.name} className="space-y-2 rounded-md border p-3">
              <div className="space-y-1">
                <p className="font-mono text-sm font-medium">{tool.name}</p>
                {tool.description ? (
                  <p className="text-xs text-muted-foreground">{tool.description}</p>
                ) : null}
              </div>
              <CopyBlock
                title={t("harness.mcp.inputSchema")}
                value={jsonText(tool.input_schema)}
              />
            </div>
          ))
        )}
      </div>

      <div className="space-y-2">
        <h3 className="text-sm font-semibold">
          {t("harness.mcp.resources")} ({server.resources.length})
        </h3>
        {server.resources.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("harness.mcp.noResources")}</p>
        ) : (
          <ul className="space-y-2">
            {server.resources.map((resource) => (
              <li key={resource.uri} className="rounded-md border px-3 py-2 text-sm">
                <p className="font-mono text-xs">{resource.uri}</p>
                {resource.name ? <p className="font-medium">{resource.name}</p> : null}
                {resource.description ? (
                  <p className="text-xs text-muted-foreground">{resource.description}</p>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="space-y-2">
        <h3 className="text-sm font-semibold">
          {t("harness.mcp.prompts")} ({server.prompts.length})
        </h3>
        {server.prompts.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("harness.mcp.noPrompts")}</p>
        ) : (
          <ul className="space-y-2">
            {server.prompts.map((prompt) => (
              <li key={prompt.name} className="rounded-md border px-3 py-2 text-sm">
                <p className="font-mono text-xs">{prompt.name}</p>
                {prompt.description ? (
                  <p className="text-xs text-muted-foreground">{prompt.description}</p>
                ) : null}
                {prompt.arguments.length ? (
                  <p className="text-xs text-muted-foreground">
                    {t("harness.mcp.arguments")}: {prompt.arguments.join(", ")}
                  </p>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </div>
    </>
  );
}

export function HarnessMcpTab({ harnessName }: { harnessName: string }) {
  const { t } = useTranslation();
  const query = useQuery({
    queryKey: ["harness-mcp", harnessName],
    queryFn: async () =>
      (await api.get<HarnessMcpView>(`/harnesses/${harnessName}/mcp`)).data,
  });

  if (query.isLoading) {
    return <Skeleton className="h-[28rem] w-full" />;
  }
  if (query.isError) {
    return (
      <Card>
        <CardContent className="space-y-2 py-10 text-center">
          <p className="text-sm font-medium">{t("errors.loadFailed")}</p>
          <p className="text-xs text-muted-foreground">{query.error.message}</p>
          <Button variant="outline" onClick={() => query.refetch()}>
            {t("harness.retry")}
          </Button>
        </CardContent>
      </Card>
    );
  }
  const view = query.data;
  if (!view) return null;

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t("harness.mcp.title")}</CardTitle>
          <CardDescription>{t("harness.mcp.hint")}</CardDescription>
        </CardHeader>
        <CardContent className="text-sm text-muted-foreground">
          {t("harness.mcp.authNote")}
        </CardContent>
      </Card>

      {view.servers.length === 0 && view.external_servers.length === 0 ? (
        <Card>
          <CardContent className="py-10 text-center text-sm text-muted-foreground">
            {t("harness.noServers")}
          </CardContent>
        </Card>
      ) : null}

      {view.servers.map((server) => (
        <Card key={server.name}>
          <CardHeader>
            <div className="flex flex-wrap items-center gap-2">
              <CardTitle className="text-base">{server.name}</CardTitle>
              <Badge variant={server.router ? "success" : "secondary"}>
                {server.transport}
              </Badge>
              {server.router ? (
                <Badge variant="info">{t("harness.mcp.router")}</Badge>
              ) : null}
            </div>
            <CardDescription className="font-mono">
              {server.directory}/{server.entrypoint}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {server.server_info.description ? (
              <p className="text-sm text-muted-foreground">
                {server.server_info.description}
              </p>
            ) : null}
            {server.error ? (
              <p className="rounded-md border border-destructive/30 bg-destructive/5 p-3 text-xs text-destructive">
                {t("harness.mcp.introspectionFailed")}: {server.error}
              </p>
            ) : null}
            {server.endpoint ? (
              <CopyBlock
                title={t("harness.mcp.endpoint")}
                value={server.endpoint}
                hint={t("harness.mcp.endpointHint")}
              />
            ) : null}
            {server.standalone ? (
              <CopyBlock
                title={t("harness.mcp.standalone")}
                value={server.standalone}
                hint={t("harness.mcp.standaloneHint")}
              />
            ) : null}
            <ServerCapabilities server={server} />
          </CardContent>
        </Card>
      ))}

      {view.external_servers.length ? (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">{t("harness.mcp.external")}</CardTitle>
            <CardDescription>{t("harness.mcp.externalHint")}</CardDescription>
          </CardHeader>
          <CardContent>
            <ul className="space-y-1 text-sm">
              {view.external_servers.map((server) => (
                <li key={server} className="font-mono">
                  {server}
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      ) : null}

      {view.integrations.length ? (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">{t("harness.mcp.integrations")}</CardTitle>
            <CardDescription>{t("harness.mcp.integrationsHint")}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {view.integrations.map((integration) => (
              <CopyBlock
                key={integration.client}
                title={t(`harness.mcp.clients.${integration.client}`, {
                  defaultValue: integration.client,
                })}
                value={integration.content}
                hint={integration.target}
              />
            ))}
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
