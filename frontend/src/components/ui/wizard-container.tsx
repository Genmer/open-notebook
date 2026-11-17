"use client"

import { ReactNode } from "react"
import { cn } from "@/lib/utils"

interface WizardStep {
  number: number
  title: string
  description: string
}

interface WizardContainerProps {
  children: ReactNode
  currentStep: number
  steps: readonly WizardStep[]
  onStepClick?: (step: number) => void
  className?: string
}

function StepIndicator({ currentStep, steps, onStepClick }: {
  currentStep: number
  steps: readonly WizardStep[]
  onStepClick?: (step: number) => void
}) {
  return (
    <div className="flex items-center justify-between px-6 py-3.5 border-b border-border/60 bg-muted/20">
      {steps.map((step, index) => {
        const isCompleted = currentStep > step.number
        const isCurrent = currentStep === step.number
        const isClickable = step.number <= currentStep && onStepClick
        
        return (
          <div key={step.number} className="flex items-center flex-1">
            <div 
              className={cn('flex items-center group', isClickable && 'cursor-pointer')}
              onClick={isClickable ? () => onStepClick(step.number) : undefined}
            >
              <div
                className={cn(
                  'flex items-center justify-center w-7 h-7 rounded-full border text-xs font-semibold transition-all',
                  isCompleted 
                    ? 'bg-primary border-primary text-primary-foreground shadow-xs' 
                    : isCurrent 
                      ? 'border-primary text-primary bg-primary/10 ring-4 ring-primary/10 shadow-xs'
                      : 'border-border/80 text-muted-foreground bg-muted/40'
                )}
              >
                {isCompleted ? "✓" : step.number}
              </div>
              <div className="ml-2.5 min-w-0">
                <p className={cn(
                  'text-xs font-medium transition-colors',
                  isCurrent ? 'text-foreground font-semibold' : isCompleted ? 'text-foreground/90' : 'text-muted-foreground'
                )}>
                  {step.title}
                </p>
                {step.description && (
                  <p className="text-[11px] text-muted-foreground/80 truncate">
                    {step.description}
                  </p>
                )}
              </div>
            </div>
            {index < steps.length - 1 && (
              <div 
                className={cn(
                  'flex-1 border-t mx-3 transition-colors',
                  isCompleted ? 'border-primary' : 'border-border/60'
                )} 
              />
            )}
          </div>
        )
      })}
    </div>
  )
}

export function WizardContainer({
  children,
  currentStep,
  steps,
  onStepClick,
  className
}: WizardContainerProps) {
  return (
    <div className={cn('flex flex-col min-h-[460px] min-w-0 overflow-hidden bg-card rounded-lg border border-border', className)}>
      <StepIndicator
        currentStep={currentStep}
        steps={steps}
        onStepClick={onStepClick}
      />

      {/* 高度不用 h-full 百分比：容器高度由 flex 算法推导（max-h 截断）时
          百分比在部分引擎解析为 auto，滚动失效；整链 flex + min-h-0 才可靠 */}
      <div className="flex flex-1 min-w-0 flex-col overflow-hidden">
        <div className="min-h-0 min-w-0 flex-1 overflow-y-auto px-6 py-5">
          {children}
        </div>
      </div>
    </div>
  )
}

export type { WizardStep }
