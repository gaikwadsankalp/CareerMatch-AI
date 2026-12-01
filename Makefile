.PHONY: eval

eval:
	docker compose run --rm --no-deps -e HF_HUB_OFFLINE=1 -v ./data/evaluation:/workspace/data/evaluation app python -m evals
