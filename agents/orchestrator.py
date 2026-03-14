import json
import random
import os
from google.adk.agents.llm_agent import Agent
from tools.game_logic import memory_service

class GameMaster:
    def __init__(self):
        # We instantiate it as an ADK Agent per constraints, even though its 
        # primary role is managing the game loop directly rather than generating LLM content.
        self.agent = Agent(
            name="GameMaster",
            model="gemini-2.5-flash",
            instruction="You are the Game Master for 'The Concept Guesser'. Your role is to initialize the game state."
        )
        self.session_service = memory_service

    def get_initial_state(self) -> tuple[str, str, list[dict]]:
        """Loads words, picks one, and returns it along with its hint and the remaining words."""
        state_file = 'game_state.json'
        
        if not os.path.exists(state_file):
            print("Error: Could not find game_state.json.")
            return "DEFAULT", "No hint", []
            
        with open(state_file, 'r') as f:
            data = json.load(f)
            words = data.get('Globe Trotter', [])
            
        if not words:
            print("Error: No secret words available in the database.")
            return "DEFAULT", "No hint", []
            
        secret_item = random.choice(words)
        words.remove(secret_item)
        return secret_item["word"], secret_item["hint"], words

game_master_instance = GameMaster()
game_master_agent = game_master_instance.agent
