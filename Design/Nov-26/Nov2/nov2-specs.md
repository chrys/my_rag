# Task 1  Model-discovery helper
Cached model-discovery helper (e.g., in src/apps/chat/llm_router.py or src/apps/projects/):
Call genai.Client(api_key=...).models.list(), filter to gemini-* models supporting "generateContent", and return {id, display_name, description, is_local: False}.
Cache the list with django.core.cache (e.g., for 6–24 hours) so opening the modal stays instant.
Fall back to the existing static Gemini list if GOOGLE_API_KEY is unset, offline, or in DJANGO_ENV=testing.
(Optional) Merge in local Ollama models by querying http://localhost:11434/api/tags with a short timeout (~1s), falling back to the static gemma4:* entries if Ollama isn't running.
UI & description display (create_project_modal.html):
Populate the <select> dynamically (either via workspace view context or an HTMX partial loaded when opening the modal).
Store data-description="{{ model.description }}" and data-local="{{ model.is_local|yesno:'true,false' }}" on each <option>:
Show the selected model's description in a clean <small> helper line below the <select> (browser <option> dropdowns truncate long text).
Replace the hardcoded array in onModalStorageTypeChanged() with a data-local check so new Gemini models automatically work with Google File Search.

# Task 2 
Remove dead fields from project model and create project UI 

# Task 3 Parameters Menu Item 
- Change Parameters to -> Project Parameters
- add a delete button that will delete the project and all related sources, confirmation needed. 