import {
  Aperture, ArrowDown, ArrowUp, BadgeCheck, Bookmark, CalendarX2, Check,
  ChevronDown, ChevronLeft, ChevronRight, Circle, CircleDot, CircleHelp, CirclePlus, Clipboard,
  Clock, Contrast, Database, DatabaseBackup, Download, Droplets, Ellipsis,
  ExternalLink, Flame, Folder, HeartPulse, Info, Keyboard, Leaf, ListPlus, ListX,
  Maximize, MessageSquareCheck, Minimize, Mountain, PanelLeft, PanelRight, PanelTop, PawPrint,
  Pause, Pencil, Play, Plus, RefreshCw, RotateCcw, RotateCw, Settings, Share,
  SlidersHorizontal, SkipBack, SkipForward, Smile, Sprout, Star, Sun, Tags,
  ThumbsUp, Trash2, TriangleAlert, Upload, UserRound, Volume2, VolumeX, Wind, X,
  createElement,
  type IconNode,
} from "lucide";

const iconNodes: Record<string, IconNode> = {
  "aperture": Aperture,
  "arrow-down": ArrowDown,
  "arrow-up": ArrowUp,
  "badge-check": BadgeCheck,
  "bookmark": Bookmark,
  "calendar-x-2": CalendarX2,
  "check": Check,
  "chevron-down": ChevronDown,
  "chevron-left": ChevronLeft,
  "chevron-right": ChevronRight,
  "circle": Circle,
  "circle-dot": CircleDot,
  "circle-help": CircleHelp,
  "circle-plus": CirclePlus,
  "clipboard": Clipboard,
  "clock": Clock,
  "contrast": Contrast,
  "database": Database,
  "database-backup": DatabaseBackup,
  "download": Download,
  "droplets": Droplets,
  "ellipsis": Ellipsis,
  "external-link": ExternalLink,
  "flame": Flame,
  "folder": Folder,
  "heart-pulse": HeartPulse,
  "info": Info,
  "keyboard": Keyboard,
  "leaf": Leaf,
  "list-plus": ListPlus,
  "list-x": ListX,
  "maximize": Maximize,
  "message-square-check": MessageSquareCheck,
  "minimize": Minimize,
  "mountain": Mountain,
  "panel-left": PanelLeft,
  "panel-right": PanelRight,
  "panel-top": PanelTop,
  "paw-print": PawPrint,
  "pause": Pause,
  "pencil": Pencil,
  "play": Play,
  "plus": Plus,
  "refresh-cw": RefreshCw,
  "rotate-ccw": RotateCcw,
  "rotate-cw": RotateCw,
  "settings": Settings,
  "share": Share,
  "sliders-horizontal": SlidersHorizontal,
  "skip-back": SkipBack,
  "skip-forward": SkipForward,
  "smile": Smile,
  "sprout": Sprout,
  "star": Star,
  "sun": Sun,
  "tags": Tags,
  "thumbs-up": ThumbsUp,
  "trash-2": Trash2,
  "triangle-alert": TriangleAlert,
  "upload": Upload,
  "user-round": UserRound,
  "volume-2": Volume2,
  "volume-x": VolumeX,
  "wind": Wind,
  "x": X,
  // Built-in tag icons use the Material icon names stored by the Python app.
  "local_fire_department": Flame,
  "thumb_up": ThumbsUp,
  "sentiment_very_satisfied": Smile,
  "schedule": Clock,
  "event_busy": CalendarX2,
  "water_drop": Droplets,
  "air": Wind,
  "blur_on": Aperture,
  "wb_sunny": Sun,
  "healing": HeartPulse,
  "sick": TriangleAlert,
  "arrow_upward": ArrowUp,
  "arrow_downward": ArrowDown,
  "pets": PawPrint,
  "person": UserRound,
  "landscape": Mountain,
  "360": CircleDot,
  "eco": Leaf,
  "grass": Sprout,
};

export function icon(name: string): SVGSVGElement {
  const element = createElement(iconNodes[name] ?? CircleHelp, {
    "aria-hidden": "true",
    "data-lucide": name,
  });
  element.setAttribute("focusable", "false");
  return element as SVGSVGElement;
}

export function hydrateIcons(root: ParentNode = document): void {
  root.querySelectorAll<HTMLElement>("span[data-lucide]").forEach(element => {
    const replacement = icon(element.dataset.lucide ?? "");
    for (const attribute of ["aria-label", "title", "role", "class"]) {
      const value = element.getAttribute(attribute);
      if (value) replacement.setAttribute(attribute, value);
    }
    if (replacement.hasAttribute("aria-label") || replacement.hasAttribute("role")) {
      replacement.removeAttribute("aria-hidden");
    }
    element.replaceWith(replacement);
  });
}
