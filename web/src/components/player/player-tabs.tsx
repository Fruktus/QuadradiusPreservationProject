"use client"

import type { KeyboardEvent } from "react"

import { well } from "@/components/player/styles"
import { cn } from "@/lib/utils"

export type PlayerTab = "stats" | "progress"

export const PLAYER_PANEL_ID = "player-panel"

const TABS: { id: PlayerTab; label: string }[] = [
  { id: "stats", label: "Stats" },
  { id: "progress", label: "Progress" },
]

export function playerTabId(tab: PlayerTab): string {
  return `player-tab-${tab}`
}

// A bank of interlocked push buttons: the chosen one stays pressed in and lit, the others pop out.
export default function PlayerTabs({ active, onChange }: { active: PlayerTab; onChange: (tab: PlayerTab) => void }) {
  function select(tab: PlayerTab, focus: boolean) {
    onChange(tab)
    if (focus) document.getElementById(playerTabId(tab))?.focus()
  }

  function onKeyDown(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0
    if (step === 0) return
    event.preventDefault()
    select(TABS[(index + step + TABS.length) % TABS.length].id, true)
  }

  return (
    <div role="tablist" aria-label="Profile sections" className={`${well} mb-3 inline-flex gap-1.5 p-1.5`}>
      {TABS.map((tab, index) => {
        const isActive = tab.id === active
        return (
          <button
            key={tab.id}
            id={playerTabId(tab.id)}
            type="button"
            role="tab"
            aria-selected={isActive}
            aria-controls={PLAYER_PANEL_ID}
            tabIndex={isActive ? 0 : -1}
            onClick={() => select(tab.id, false)}
            onKeyDown={(event) => onKeyDown(event, index)}
            className={cn(
              "rounded-sm border-2 px-5 py-1.5 font-rajdhani text-[13px] font-bold uppercase tracking-[3px]",
              "outline-none transition-[background-color,border-color,box-shadow,transform,color] duration-100",
              "focus-visible:ring-2 focus-visible:ring-[#e2472f] focus-visible:ring-offset-1 focus-visible:ring-offset-[#200404]",
              isActive
                ? // pressed in and lit
                  "translate-y-[2px] border-[#8a2814] bg-[#e2472f] text-[#7a1f14] shadow-[inset_0_2px_5px_rgba(0,0,0,0.35),0_1px_0_#8a2814]"
                : // popped out, unlit
                  "translate-y-0 border-[#200404] bg-[#3a0a0a] text-[#e0aaaa] shadow-[inset_0_1px_0_rgba(255,150,150,0.25),0_3px_0_#1a0303] hover:bg-[#5a1010]"
            )}
          >
            {tab.label}
          </button>
        )
      })}
    </div>
  )
}
