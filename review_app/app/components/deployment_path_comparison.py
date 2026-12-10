"""Compare directory levels and highlight changes within folder names."""

from html import escape

from nicegui import ui

from review_app.app.translations import t
from review_app.backend.deployment_review import compare_folder_paths


def _highlight(text, changed):
    if changed is None:
        return escape(text)
    classes = "text-warning font-semibold underline" if changed else "text-positive"
    return f'<span class="{classes}">{escape(text)}</span>'


def render_path_comparison(source_folder, target_folder):
    with (
        ui.card()
        .classes("w-full gap-2")
        .mark("deployment-review-path-comparison")
        .props('data-testid="deployment-review-path-comparison"')
    ):
        ui.label(t("deployment_review_path_comparison")).classes("text-subtitle1")
        with ui.element("div").classes("w-full grid grid-cols-2 gap-x-4 gap-y-1 items-start"):
            ui.label(t("deployment_review_folder_footage")).classes("text-caption")
            ui.label(t("deployment_review_target_footage")).classes("text-caption")
            for row in compare_folder_paths(source_folder, target_folder):
                for segments in row:
                    ui.html("".join(_highlight(**segment) for segment in segments)).classes(
                        "font-mono text-caption whitespace-pre-wrap break-all"
                    )
