import argparse
import copy
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from agent_video.agents.workflow_agent import WorkflowAgent
from agent_video.concurrency import get_global_resource_manager
from agent_video.config import load_config
from agent_video.env import load_dotenv
from agent_video.logging_utils import setup_logging


IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


def runtime_metrics_path_for_output(output_dir: str | Path) -> str:
    return str(Path(output_dir) / "_runtime" / "runtime_metrics.json")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Closed-loop Agent for first-frame-to-video generation."
    )
    parser.add_argument("--image", default=None, help="指定单张首帧图片路径；不传时批量处理 input_dir")
    parser.add_argument("--input-dir", default=None, help="批量输入图片目录；默认读取配置 paths.input_dir")
    parser.add_argument("--task-id", default=None, help="单图运行时使用的任务 ID；批量运行时默认使用图片文件名")
    parser.add_argument("--config", default="config/default.yaml", help="配置文件路径")
    parser.add_argument("--env-file", default=".env", help="环境变量文件路径")
    parser.add_argument("--output-dir", default=None, help="覆盖配置中的输出目录")
    parser.add_argument("--max-subtasks", type=int, default=None, help="覆盖最大子任务数量")
    parser.add_argument("--max-attempts", type=int, default=None, help="覆盖每个子任务最大尝试次数")
    parser.add_argument("--max-cases", type=int, default=None, help="批量运行时同时处理的 case 数")
    parser.add_argument("--dry-run", action="store_true", help="不调用外部 API，跑通状态机")
    parser.add_argument("--real-run", action="store_true", help="调用真实 API")
    parser.add_argument("--no-resume", action="store_true", help="忽略已有 state.json，从头运行")
    return parser


def collect_input_images(input_dir: Path) -> list[Path]:
    if not input_dir.exists():
        raise FileNotFoundError(f"Input directory not found: {input_dir}")
    if not input_dir.is_dir():
        raise NotADirectoryError(f"Input path is not a directory: {input_dir}")

    images = sorted(
        path for path in input_dir.iterdir()
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
    )
    if not images:
        suffixes = ", ".join(sorted(IMAGE_SUFFIXES))
        raise FileNotFoundError(f"No input images found in {input_dir}. Supported suffixes: {suffixes}")
    return images


def resolve_run_images(args: argparse.Namespace, config: dict) -> list[Path]:
    if args.image:
        return [Path(args.image)]
    return collect_input_images(Path(args.input_dir or config["paths"]["input_dir"]))


def run_single_case(
    config: dict,
    logger,
    resource_manager,
    image_path: Path,
    instruction: str,
    task_id: str | None,
) -> Path:
    resource_manager.mark_case_started()
    agent = WorkflowAgent(config=copy.deepcopy(config), project_root=PROJECT_ROOT, logger=logger)
    return agent.run(image_path=image_path, instruction=instruction, task_id=task_id)


def main() -> None:
    args = build_parser().parse_args()
    load_dotenv(PROJECT_ROOT / args.env_file)

    config = load_config(PROJECT_ROOT / args.config, project_root=PROJECT_ROOT)
    if args.output_dir:
        config["paths"]["output_dir"] = str(Path(args.output_dir))
        config.setdefault("concurrency", {})["runtime_metrics_file"] = runtime_metrics_path_for_output(
            config["paths"]["output_dir"]
        )
    if args.max_subtasks is not None:
        config["agent"]["max_subtasks"] = args.max_subtasks
    if args.max_attempts is not None:
        config["agent"]["max_attempts_per_subtask"] = args.max_attempts
        config["agent"]["max_video_retries"] = args.max_attempts
    if args.max_cases is not None:
        config.setdefault("concurrency", {})["max_cases"] = args.max_cases
    if args.dry_run:
        config["project"]["dry_run"] = True
    if args.real_run:
        config["project"]["dry_run"] = False
    if args.no_resume:
        config["agent"]["resume"] = False

    logger = setup_logging(config)
    logger.info("effective_config=%s", config)
    resource_manager = get_global_resource_manager(config=config, logger=logger)

    image_paths = resolve_run_images(args, config)
    if args.task_id and len(image_paths) > 1:
        raise ValueError("--task-id can only be used when --image selects a single input image.")
    max_cases = int(config.get("concurrency", {}).get("max_cases", 1) or 1)
    if max_cases < 1:
        raise ValueError("--max-cases must be >= 1")
    resource_manager.set_batch(len(image_paths))

    instruction = config.get("project", {}).get("default_instruction", "")
    failures: list[tuple[Path, str]] = []

    if len(image_paths) == 1 or max_cases == 1:
        for image_path in image_paths:
            logger.info("run_input=%s", image_path)
            try:
                final_path = run_single_case(
                    config=config,
                    logger=logger,
                    resource_manager=resource_manager,
                    image_path=image_path,
                    instruction=instruction,
                    task_id=args.task_id,
                )
                logger.info("final_output=%s", final_path)
                resource_manager.mark_case_finished(failed=False)
            except Exception as exc:
                logger.exception("run_failed image=%s", image_path)
                failures.append((image_path, str(exc)))
                resource_manager.mark_case_finished(failed=True)
    else:
        worker_count = min(max_cases, len(image_paths))
        logger.info("batch_parallel_run cases=%s workers=%s", len(image_paths), worker_count)
        with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="case-worker") as executor:
            future_to_path = {
                executor.submit(
                    run_single_case,
                    config,
                    logger,
                    resource_manager,
                    image_path,
                    instruction,
                    None,
                ): image_path
                for image_path in image_paths
            }
            for image_path in image_paths:
                logger.info("run_input=%s", image_path)
            for future in as_completed(future_to_path):
                image_path = future_to_path[future]
                try:
                    final_path = future.result()
                    logger.info("final_output=%s", final_path)
                    resource_manager.mark_case_finished(failed=False)
                except Exception as exc:
                    logger.exception("run_failed image=%s", image_path)
                    failures.append((image_path, str(exc)))
                    resource_manager.mark_case_finished(failed=True)

    if failures:
        summary = "; ".join(f"{path}: {error}" for path, error in failures)
        raise RuntimeError(f"{len(failures)} input image(s) failed: {summary}")


if __name__ == "__main__":
    main()
