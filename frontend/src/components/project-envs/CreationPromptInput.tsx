'use client'

import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { useTranslation } from '@/lib/hooks/use-translation'

interface CreationPromptInputProps {
  idPrefix: string
  value: string
  onChange: (value: string) => void
  disabled?: boolean
}

// 素材框提示词输入：仅影响本框的 generate/regenerate/paragraph，随 save 持久化
export function CreationPromptInput({
  idPrefix,
  value,
  onChange,
  disabled = false,
}: CreationPromptInputProps) {
  const { t } = useTranslation()
  // idPrefix 由调用方传完整前缀（creation-prompt-<stage>），组件内不再二次拼接
  return (
    <div className="space-y-1.5">
      <Label htmlFor={idPrefix} className="text-xs">
        {t('projectEnvs.creation.promptLabel')}
      </Label>
      <Textarea
        id={idPrefix}
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        rows={2}
        maxLength={2000}
        placeholder={t('projectEnvs.creation.promptPlaceholder')}
        data-testid={idPrefix}
        className="text-xs leading-relaxed"
      />
      <p className="text-[11px] text-muted-foreground">
        {t('projectEnvs.creation.promptHint')}
      </p>
    </div>
  )
}
