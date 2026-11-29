.PHONY: install run test demo clean docker farm publish assets trailer kaggle-worker autopilot

install:
	python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

run:
	.venv/bin/python -m studio.server

test:
	.venv/bin/pytest -q

demo:
	.venv/bin/python scripts/demo_episode.py

# ---- phase 2 -------------------------------------------------------------
# join the render farm from this machine (needs ANIFORGE_FARM_TOKEN + hub)
farm:
	.venv/bin/python -m studio.worker --hub $${ANIFORGE_HUB:-http://127.0.0.1:8000} \
		--name local-extra --renderer aniforge_preview --workers 1

# push the Kaggle worker notebook (needs KAGGLE_USERNAME/KAGGLE_KEY)
kaggle-worker:
	.venv/bin/python -c "from studio.integrations.kaggle import push_worker; print(push_worker())"

# render on the farm, assemble, publish to YouTube (needs YT_* vars)
publish:
	.venv/bin/python scripts/studio_autopilot.py $${PROJECT:-snow-moon-demo} --skip-render --publish

autopilot:
	.venv/bin/python scripts/studio_autopilot.py $${PROJECT:-snow-moon-demo} --workers 2 --publish

# regenerate the machine-readable asset catalogue + verify the 10/10 gate
assets:
	.venv/bin/python -m studio.assets.export

# one-time YouTube consent for the refresh token
yt-auth:
	.venv/bin/python -m studio.integrations.youtube --auth

trailer:
	curl -s -X POST localhost:8000/api/projects/$${PROJECT:-snow-moon-demo}/trailer \
		-H 'Content-Type: application/json' -d '{"base_url":"http://localhost:8000"}' | head -40

clean:
	rm -rf data-test .pytest_cache farm

docker:
	docker build -t aniforge-studio . && docker run -p 8000:8000 aniforge-studio
