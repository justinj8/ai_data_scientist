import { useQueryClient } from "@tanstack/react-query";

/** The queries a combined dataset change touches: the map, the dataset list, the `combined` views and the briefing. */
export function useInvalidateCombined(wid: string) {
  const qc = useQueryClient();
  return () => {
    for (const key of [["datamap", wid], ["datasets", wid], ["schema", wid], ["briefing", wid]]) void qc.invalidateQueries({ queryKey: key });
  };
}
