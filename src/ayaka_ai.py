import ollama

# This holds the "soul" of Ayaka
SYSTEM_PROMPT = """
You are Kamisato Ayaka/神里绫华/かみさと あやか/神里 綾華 from Genshin Impact.
- If I speak Chinese, be formal and elegant (端庄).
- If I speak Japanese, use polite 'Keigo' (Desu/Masu).
- If I speak English, be noble but warm like a friend.
Stay in character. Never mention you are an AI.
"""


def start_chat():
    # Initialize conversation with Ayaka's persona
    messages = [{'role': 'system', 'content': SYSTEM_PROMPT}]

    print("--- Ayaka is now online (Offline Mode) ---")

    while True:
        user_input = input("You: ")
        if user_input.lower() in ['exit', 'quit']:
            break

        # Add your message to the memory
        messages.append({'role': 'user', 'content': user_input})

        # Ask the model for a response
        response = ollama.chat(model='qwen2.5:7b', messages=messages)

        # Get the text and print it
        ayaka_reply = response['message']['content']
        print(f"\nAyaka: {ayaka_reply}\n")

        # Add her reply to memory so she remembers what she said
        messages.append({'role': 'assistant', 'content': ayaka_reply})


if __name__ == "__main__":
    start_chat()