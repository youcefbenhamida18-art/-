.PHONY: install run test demo clean

install:
	python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

run:
	.venv/bin/python -m studio.server

test:
	.venv/bin/pytest -q

demo:
	.venv/bin/python scripts/demo_episode.py

clean:
	rm -rf data-test .pytest_cache

docker:
	docker build -t aniforge-studio . && docker run -p 8000:8000 aniforge-studio
