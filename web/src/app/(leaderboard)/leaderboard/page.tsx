'use client';

import { useEffect, useState, type ComponentProps } from 'react';
import Link from 'next/link';
import Tape from '@/components/ui/tape';

import MessagePanel from '@/components/ui/message-panel';
import MetalPanelScrewed from '@/components/ui/metal-panel-screwed';
import { sectionTitle, well } from '@/components/player/styles';

import { getLoggedInUsername, loginUrlWithRedirect } from '@/lib/auth';
import { fetchLeaderboard, type Leaderboard } from '@/lib/leaderboard';
import { playerProfileHref } from '@/lib/player';

type State = { status: 'loading' } | { status: 'ok'; leaderboard: Leaderboard } | { status: 'error' };

// Centering helper
function LeaderboardMessage(props: ComponentProps<typeof MessagePanel>) {
  return (
    <div className="flex flex-1 items-center justify-center bg-base-500">
      <MessagePanel {...props} />
    </div>
  );
}

// The server responds with numeric dates, this turns them into worded date
function monthTitle(year: number, month: number): string {
  return new Date(Date.UTC(year, month - 1, 1)).toLocaleDateString(undefined, {
    year: 'numeric',
    month: 'long',
    timeZone: 'UTC',
  });
}

export default function LeaderboardPage() {
  const [state, setState] = useState<State>({ status: 'loading' });

  useEffect(() => {
    let cancelled = false;

    void (async () => {
      // The leaderboard is for logged in players only
      if ((await getLoggedInUsername()) === null) {
        window.location.assign(loginUrlWithRedirect());
        return;
      }

      const result = await fetchLeaderboard();
      if (cancelled) return;
      setState(result.status === 'ok' ? { status: 'ok', leaderboard: result.leaderboard } : { status: 'error' });
    })();

    return () => {
      cancelled = true;
    };
  }, []);

  switch (state.status) {
    case 'loading':
      return <LeaderboardMessage message="Loading leaderboard..." variant="busy" />;
    case 'error':
      return <LeaderboardMessage message="Could not load the leaderboard" variant="error" />;
    case 'ok':
      return <Board leaderboard={state.leaderboard} />;
  }
}

// Alternating rows: regular red / brighter red
const rowStyle = ['bg-[#3a0a0a]', 'bg-[#5c1212]'];

function Board({ leaderboard }: { leaderboard: Leaderboard }) {
  const { entries } = leaderboard;

  return (
    <div className="min-h-0 flex-1 overflow-y-auto bg-base-500 p-3 sm:p-6">
      <MetalPanelScrewed className="mx-auto w-full max-w-3xl p-5 sm:p-7">
        <div className={`${well} relative px-4 py-3`}>
          <h1 className="font-dotmatrix text-2xl tracking-wide text-input-text">Leaderboard</h1>
          <span className="font-rajdhani text-[12px] font-bold uppercase tracking-[2px] text-[#b97070]">
            {monthTitle(leaderboard.year, leaderboard.month)}
          </span>
          <Tape className="absolute -bottom-3 -right-3 -rotate-[8deg] sm:-bottom-4 sm:-right-5">resets on the 1st</Tape>
        </div>

        <section aria-labelledby="ranking-title" className="mt-5">
          <h2 id="ranking-title" className={`${sectionTitle} !text-[18px]`}>
            Ranking
          </h2>
          {entries.length === 0 ? (
            <div className={`${well} px-3 py-6 text-center font-dotmatrix text-lg text-[#b97070]`}>
              no matches played this month yet
            </div>
          ) : (
            <div className={`${well} overflow-x-auto`}>
              <table className="w-full border-collapse">
                <thead>
                  <tr className="font-rajdhani text-[12px] font-bold uppercase tracking-[1px] text-[#b97070]">
                    <th scope="col" className="w-16 px-3 py-1.5 text-left">
                      No
                    </th>
                    <th scope="col" className="px-3 py-1.5 text-left">
                      Username
                    </th>
                    <th scope="col" className="w-24 px-3 py-1.5 text-right">
                      Elo
                    </th>
                  </tr>
                </thead>
                <tbody className="font-dotmatrix text-base leading-tight text-input-text [-webkit-text-stroke:0.1px]">
                  {entries.map((entry, i) => (
                    <tr key={entry.position} className={rowStyle[i % rowStyle.length]}>
                      <td className="px-3 py-0.5">{entry.position}</td>
                      <td className="break-all px-3 py-0.5">
                        <Link
                          href={playerProfileHref(entry.username)}
                          className="!text-input-text underline-offset-2 hover:!text-[#ffaaaa] hover:underline"
                        >
                          {entry.username}
                        </Link>
                      </td>
                      <td className="px-3 py-0.5 text-right">{entry.rating ?? '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </MetalPanelScrewed>
      <p className="mx-auto mt-3 max-w-3xl text-center font-rajdhani text-[11px] font-bold tracking-wide text-[#777]">
        The leaderboard is updated periodically, so recent matches may take a few minutes to show up.
      </p>
    </div>
  );
}
