import { Check } from "lucide-react";

export const IMPORT_WIZARD_STEPS = [
  { id: 1, label: "Upload" },
  { id: 2, label: "Preprocessing" },
  { id: 3, label: "AutoMapping" },
  { id: 4, label: "Cleanup" },
  { id: 5, label: "Review" },
  { id: 6, label: "Submit" },
] as const;

export function ImportStepper({
  currentStep,
  onStepClick,
}: {
  currentStep: number;
  onStepClick?: (step: number) => void;
}) {
  return (
    <nav aria-label="Import workflow progress" className="w-full overflow-x-auto py-1">
      <ol className="flex items-center justify-between min-w-[640px] gap-2">
        {IMPORT_WIZARD_STEPS.map((step, idx) => {
          const isCompleted = step.id < currentStep;
          const isActive = step.id === currentStep;
          const canClick = Boolean(onStepClick && isCompleted);

          return (
            <li key={step.id} className="flex items-center flex-1 last:flex-none">
              <button
                type="button"
                disabled={!canClick}
                onClick={() => canClick && onStepClick?.(step.id)}
                className={`flex items-center gap-2 text-sm whitespace-nowrap transition-colors ${
                  canClick ? "cursor-pointer hover:opacity-80" : "cursor-default"
                }`}
              >
                <span
                  className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-xs font-semibold transition-colors ${
                    isCompleted
                      ? "bg-emerald-600 text-white"
                      : isActive
                      ? "bg-indigo-600 text-white shadow-sm ring-4 ring-indigo-600/15"
                      : "border border-border bg-background text-muted-foreground"
                  }`}
                >
                  {isCompleted ? <Check className="h-3.5 w-3.5 stroke-[2.5]" /> : step.id}
                </span>
                <span
                  className={`text-xs sm:text-sm ${
                    isCompleted
                      ? "font-medium text-emerald-700 dark:text-emerald-400"
                      : isActive
                      ? "font-semibold text-indigo-600 dark:text-indigo-400"
                      : "font-medium text-muted-foreground"
                  }`}
                >
                  {step.label}
                </span>
              </button>

              {idx < IMPORT_WIZARD_STEPS.length - 1 && (
                <div
                  className={`mx-3 h-px flex-1 transition-colors ${
                    isCompleted ? "bg-emerald-500/50" : "bg-border"
                  }`}
                />
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
