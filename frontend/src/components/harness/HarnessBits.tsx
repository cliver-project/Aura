import { CheckCircle2, Circle } from "lucide-react";
import { useTranslation } from "react-i18next";

import type {
  HarnessEvalRun,
  HarnessStep,
  HarnessValidationRecord,
} from "@/api/types";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

export function jsonText(payload: unknown): string {
  return JSON.stringify(payload ?? null, null, 2);
}

export function formatHarnessDate(value: string | null | undefined): string {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

export function HarnessStepList({ steps }: { steps: HarnessStep[] }) {
  const { t } = useTranslation();
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      {steps.map((step) => (
        <div
          key={step.id}
          className="flex items-center gap-2 rounded-md border px-3 py-2 text-sm"
        >
          {step.complete ? (
            <CheckCircle2 className="size-4 text-emerald-600" />
          ) : (
            <Circle className="size-4 text-muted-foreground" />
          )}
          <span>{t(`harness.steps.${step.id}`)}</span>
        </div>
      ))}
    </div>
  );
}

export function HarnessValidationCard({
  record,
  output,
}: {
  record: HarnessValidationRecord;
  output?: string;
}) {
  const { t } = useTranslation();
  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center gap-2">
          <CardTitle className="text-base">{t("harness.validation.title")}</CardTitle>
          <Badge variant={record.valid ? "success" : "destructive"}>
            {record.valid ? t("harness.validation.passed") : t("harness.validation.failed")}
          </Badge>
          {record.stale ? <Badge variant="muted">{t("harness.validation.stale")}</Badge> : null}
        </div>
        {record.checked_at ? (
          <CardDescription>
            {t("harness.validation.checkedAt")}: {formatHarnessDate(record.checked_at)}
          </CardDescription>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-2 text-sm">
        {record.checks.length ? (
          <p className="text-muted-foreground">
            {t("harness.validation.checks")}: {record.checks.join(", ")}
          </p>
        ) : null}
        {record.error ? (
          <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-md border border-destructive/30 bg-destructive/5 p-3 text-xs">
            {record.error}
          </pre>
        ) : null}
        {output ? (
          <details>
            <summary className="cursor-pointer text-xs text-muted-foreground">
              {t("harness.validation.output")}
            </summary>
            <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-md border bg-muted/30 p-3 text-xs">
              {output}
            </pre>
          </details>
        ) : null}
      </CardContent>
    </Card>
  );
}

export function HarnessEvalCard({ record }: { record: HarnessEvalRun }) {
  const { t } = useTranslation();
  const passed = record.status === "passed";
  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center gap-2">
          <CardTitle className="text-base">{t("harness.evalResults")}</CardTitle>
          <Badge variant={passed ? "success" : "destructive"}>
            {t(`harness.evalStatus.${record.status}`, {
              defaultValue: record.status,
            })}
          </Badge>
          {record.stale ? <Badge variant="muted">{t("harness.validation.stale")}</Badge> : null}
          <span className="text-xs text-muted-foreground">
            {t("harness.evalPassedCount", {
              passed: record.passed,
              failed: record.failed,
            })}
          </span>
        </div>
        {record.checked_at ? (
          <CardDescription>
            {t("harness.validation.checkedAt")}: {formatHarnessDate(record.checked_at)}
            {record.exit_code !== null && record.exit_code !== undefined
              ? ` · ${t("harness.evalExitCode", { code: record.exit_code })}`
              : ""}
          </CardDescription>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {record.cases.length ? (
          <ul className="space-y-2">
            {record.cases.map((testCase) => (
              <li key={testCase.name} className="rounded-md border px-3 py-2">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant={testCase.status === "passed" ? "success" : "destructive"}>
                    {t(`harness.evalStatus.${testCase.status}`, {
                      defaultValue: testCase.status,
                    })}
                  </Badge>
                  <span className="font-medium">{testCase.name}</span>
                </div>
                {testCase.failures.length ? (
                  <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-destructive">
                    {testCase.failures.map((failure) => (
                      <li key={failure}>{failure}</li>
                    ))}
                  </ul>
                ) : null}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-muted-foreground">{t("harness.evalNoCases")}</p>
        )}
        {record.error ? (
          <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-md border border-destructive/30 bg-destructive/5 p-3 text-xs">
            {record.error}
          </pre>
        ) : null}
        {record.output ? (
          <details>
            <summary className="cursor-pointer text-xs text-muted-foreground">
              {t("harness.evalOutput")}
            </summary>
            <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-md border bg-muted/30 p-3 text-xs">
              {record.output}
            </pre>
          </details>
        ) : null}
      </CardContent>
    </Card>
  );
}

export function HarnessPanel({ title, value }: { title: string; value: string }) {
  return (
    <div className="space-y-2">
      <h4 className="text-sm font-medium">{title}</h4>
      <pre className="max-h-[32rem] overflow-auto whitespace-pre-wrap break-words rounded-md border bg-muted/30 p-3 text-xs">
        {value}
      </pre>
    </div>
  );
}
