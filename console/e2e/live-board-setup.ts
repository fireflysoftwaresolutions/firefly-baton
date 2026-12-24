import {staleBuild} from './live-board-host.ts';

/** The flows test the built file: refuse to run them on a build that is missing or older than its sources. */
export default function refuseStaleBuild(): void {
  const why = staleBuild();
  if (why) throw new Error(why);
}
