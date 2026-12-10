import type { Named } from "../shared/dom";

export type Catalog = {
  annotator: string;
  username: string;
  projects: (Named & { video_count: number })[];
  behaviors: (Named & { key: string; name_en?: string; name_fr?: string | null })[];
  tags: (Named & {
    eligible: boolean;
    video_eligible: boolean;
    species_individual_eligible: boolean;
    distance_individual_eligible: boolean;
    name_en?: string;
    name_fr?: string | null;
  })[];
};
